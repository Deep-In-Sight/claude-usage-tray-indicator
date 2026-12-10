// Unit tests for the Clawd block helpers (no shell, no D-Bus).
//
// Run from the repo:  gjs -m tests/test_clawd.js

import {
    FRAME_LEN, accountStateOf, cardLayout, clawdBlock, figureBody, pairFailNote, figureShapes, frameLeds, linkDot,
    shouldFetchOnRequest, usageArgs, usageLines,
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
    equal(clawdBlock(null, now), {title: 'Clawd link not running', pill: null, rows: [], hint: '', showPair: false, showBlock: true},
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
    const states = [
        ['asleep', {text: 'asleep', kind: 'off'}, 'Tap Clawd to wake it'],
        ['standalone', {text: 'on Wi-Fi', kind: 'info'}, 'Clawd is fetching usage itself'],
        ['setup', {text: 'in setup', kind: 'info'}, "Clawd's setup hotspot is open"],
        ['restarting', {text: 'restarting', kind: 'off'}, 'Restarting, back in a moment'],
        ['out_of_reach', {text: 'out of reach', kind: 'off'}, 'Off, out of battery or too far away'],
        ['', {text: 'out of reach', kind: 'off'}, 'Off, out of battery or too far away'],
        [undefined, {text: 'out of reach', kind: 'off'}, 'Off, out of battery or too far away'],
        ['bogus', {text: 'out of reach', kind: 'off'}, 'Off, out of battery or too far away'],
    ];
    for (const link of ['away', 'connecting', 'paused']) {
        for (const [reason, pill, hint] of states) {
            const tag = `${link}/${reason}`;
            const b = clawdBlock(st({link, away_reason: reason, last_seen: seen, battery_pct: 78}), now);
            equal(b.pill, pill, `${tag} pill`);
            equal(b.rows, [{key: 'Last seen', value: '17:40 · battery 78%'}], `${tag} rows`);
            equal(b.hint, hint, `${tag} hint`);
            equal(b.showPair, false, `${tag}: no Pair`);
        }
        equal(linkDot(st({link})), 'away', `${link} dot`);
    }
    equal(clawdBlock(st({away_reason: 'asleep'}), now).pill, {text: 'connected', kind: 'ok'},
        'connected ignores a stale away_reason');
    equal(clawdBlock(st({link: 'away', last_seen: 0, battery_pct: -1}), now).rows[0].value,
        'not seen yet', 'away and never seen');
}
{
    const b = clawdBlock(st({link: 'unpaired'}), now);
    equal(b, {title: 'Clawd', pill: null, rows: [], hint: '', showPair: true, showBlock: false},
        'unpaired: only the Pair button');
    equal(linkDot(st({link: 'unpaired'})), null, 'unpaired: no dot');
    equal(clawdBlock(st({link: 'unpaired'}), now, 0, true), clawdBlock(st({link: 'pairing'}), now),
        'Pair tapped while still unpaired: first-pairing card at once');
    equal(clawdBlock(st({link: 'unpaired'}), now, 0, true).showPair, false, 'tapped: no Pair button');
    equal(clawdBlock(st({link: 'away', away_reason: 'asleep'}), now, 0, true).pill.text, 'asleep',
        'the tap only matters while unpaired');
    equal(pairFailNote('Clawd not found'), 'Pairing failed: Clawd not found. Try again.', 'failure note');
    equal(pairFailNote('Clawd not found.'), 'Pairing failed: Clawd not found. Try again.', 'no double period');
    equal(clawdBlock(st({link: 'pairing'}), now),
        {title: 'Clawd', pill: {text: 'pairing', kind: 'pair'}, rows: [],
            hint: "Hold Clawd's head for 6 seconds", showPair: false, showBlock: true},
        'first pairing: pill + hint, no rows, no Pair');
    {
        const c = clawdBlock(st({link: 'connecting', last_seen: 0}), now);
        equal([c.pill, c.hint], [{text: 'Connecting…', kind: 'off'}, ''], 'fresh start connecting');
        const c2 = clawdBlock(st({link: 'connecting', last_seen: 1765000000}), now);
        equal(c2.pill.text, 'out of reach', 'connecting after having seen it: not "Connecting"');
    }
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

// -- card layout per state
{
    const limits = parseLimits({
        limits: [
            {kind: 'weekly_all', percent: 45, resets_at: '2026-12-14T09:00:00+00:00'},
            {kind: 'weekly_scoped', percent: 9, resets_at: '2026-12-14T09:00:00+00:00',
                scope: {model: {id: null, display_name: 'Fable'}, surface: null}},
        ],
    });
    const lines = usageLines(limits, now);
    equal(lines.map(l => [l.name, l.percent]), [['All models', '45%'], ['Fable', '9%']], 'usage line names');
    const mon = limits.weekly.resetsAt;
    const when = `${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][mon.getDay()]} ` +
        `${String(mon.getHours()).padStart(2, '0')}:${String(mon.getMinutes()).padStart(2, '0')}`;
    equal(lines[0].reset, `resets ${when}`, 'reset text like the rows, without the countdown');

    const conn = cardLayout(st({}), limits, now);
    equal(conn.weeklyBars, false, 'connected: bars hidden');
    equal(conn.usageLines.length, 2, 'connected: two usage lines');
    for (const link of ['away', 'connecting', 'paused', 'pairing', 'unpaired']) {
        const l = cardLayout(st({link}), limits, now);
        equal([l.weeklyBars, l.usageLines], [true, []], `${link}: bars shown, no usage lines`);
    }
    equal(cardLayout(null, limits, now).weeklyBars, true, 'helper not running: bars shown');
    const noFable = usageLines(parseLimits({seven_day: SAMPLE.seven_day, limits: [SAMPLE.limits[0]]}), now);
    equal(noFable.map(l => l.name), ['All models'], 'no Fable limit: Fable line omitted');
    equal(cardLayout(st({}), parseLimits({}), now), {weeklyBars: true, usageLines: []},
        'connected but no numbers yet: bars (loading) stay');
}

// -- header: no Clawd icon, no alias (extension.js source; the shell cannot load here)
{
    const src = new TextDecoder().decode(imports.gi.GLib.file_get_contents(
        'claude-usage@localhost/extension.js')[1]);
    const header = src.slice(src.indexOf('const header ='), src.indexOf('card.add_child(header)'));
    equal(header.includes('St.Icon'), false, 'header has no icon');
    equal(src.includes('Weekly usage · '), false, 'header has no account alias');
    equal(header.includes("text: 'Weekly usage'"), true, 'header keeps the title');
    equal(header.includes('this._updated'), true, 'header keeps Updated');
}

// -- frame colours (full-scale, drawn as they are)
{
    const frame = new Uint8Array(FRAME_LEN);
    frame.set([255, 255, 255], 0);          // eye_l
    frame.set([192, 97, 203], 3);           // eye_r
    frame.set([0, 227, 0], 6);              // top 1
    frame.set([0, 91, 0], 9);               // top 2 (40 % of full)
    frame.set([102, 0, 0], 3 * 12);         // bottom 1
    const leds = frameLeds(frame);
    equal(leds.length, 22, '22 LEDs');
    equal(leds[0], [255, 255, 255], 'eye_l as sent');
    equal(leds[1], [192, 97, 203], 'eye_r as sent');
    equal(leds[2], [0, 227, 0], 'full segment as sent');
    equal(leds[3], [0, 91, 0], 'partial segment as sent, not rescaled');
    equal(leds[4], null, 'unlit segment is off');
    equal(leds[12], [102, 0, 0], 'bottom segment 1 is LED 13');
    equal(leds[21], null, 'last LED off');
    const lone = new Uint8Array(FRAME_LEN);
    lone.set([0, 20, 0], 6);
    equal(frameLeds(lone)[2], [0, 20, 0], 'a lone dim segment stays dim');
    equal(frameLeds(new Uint8Array(FRAME_LEN)).every(l => l === null), true, 'all zero: all off');
    equal(frameLeds(null).every(l => l === null), true, 'no frame: all off');
    equal(frameLeds(new Uint8Array(10)).every(l => l === null), true, 'short frame: all off');
}

// -- pairing window while connected
{
    const open = st({pairing_left_s: 102});
    const b = clawdBlock(open, now, 0);
    equal(b.pill, {text: 'pairing', kind: 'pair'}, 'pairing pill');
    equal(b.rows[1], {key: 'State', value: 'pairing window · 1:42 left'}, 'time left');
    equal(b.showPair, false, 'no Pair item while connected');
    equal(clawdBlock(open, now, 3.9).rows[1].value, 'pairing window · 1:39 left', 'counts down locally');
    equal(clawdBlock(open, now, 5).rows[1].value, 'pairing window · 1:37 left', 'zero-padded seconds');
    equal(clawdBlock(st({pairing_left_s: 65}), now, 5).rows[1].value, 'pairing window · 1:00 left', 'minute');
    const closed = clawdBlock(open, now, 102);
    equal([closed.pill.text, closed.rows[1].value, closed.showPair], ['connected', 'awake · BLE mode', false],
        'window ran out locally: back to connected');
    equal(clawdBlock(st({pairing_left_s: 0}), now).pill.text, 'connected', 'window closed');
    equal(clawdBlock(st({}), now).showPair, false, 'no field: no Pair item');
    equal(cardLayout(open, parseLimits(SAMPLE), now).weeklyBars, false, 'pairing while connected: connected layout');
}

// -- figure shapes
{
    const off = Array(22).fill(null);
    const shapes = figureShapes(off, 0.45);
    const byKind = k => shapes.find(s => s.kind === k);
    equal(shapes.filter(s => s.kind.endsWith('_bg')).length, 20, '20 chest segments');
    equal(shapes.some(s => s.kind.endsWith('_glow')), false, 'LEDs off: no glow');
    equal(byKind('body').color, [217, 119, 87, 0.45], 'dimmed body');
    equal([byKind('body').x, byKind('body').y, byKind('body').w, byKind('body').h], [10, 0, 76, 56], 'body shape');
    equal(shapes.filter(s => s.kind === 'leg').length, 4, 'four legs');
    equal(shapes.some(s => s.kind === 'outline' || s.kind.includes('dash')), false, 'no outline around the figure');
    equal(byKind('eye_l').color, [28, 20, 16, 0.45], 'eye off is a dark window');

    const leds = Array(22).fill(null);
    leds[0] = [255, 255, 255];
    leds[1] = [192, 97, 203];
    leds[2] = [0, 255, 0];          // top 1
    leds[3] = [0, 100, 0];          // top 2, dim: no glow
    leds[12] = [255, 0, 0];         // bottom 1
    const lit = figureShapes(leds, 1);
    const k = n => lit.find(s => s.kind === n);
    equal(k('eye_l').color, [255, 255, 255, 1], 'eye_l from the frame');
    equal(k('eye_r').color, [192, 97, 203, 1], 'eye_r from the frame');
    equal(k('top_1').color, [0, 255, 0, 1], 'top segment 1 = leftmost');
    equal(k('top_1').x < k('top_2_bg').x, true, 'segments run left to right');
    equal(k('top_2').color, [0, 100, 0, 1], 'dim segment colour');
    equal(k('top_2_glow'), undefined, 'dim segment: no glow');
    equal(k('top_1_glow') !== undefined, true, 'bright segment glows');
    equal(k('bottom_1').color, [255, 0, 0, 1], 'bottom segment 1 from LED 13');
    equal(k('bottom_1').y > k('top_1').y, true, 'bottom bar is below the top bar');
    equal(k('top_3'), undefined, 'unlit segment has no lit rectangle');
    equal(figureBody(st({})), 1, 'connected body');
    equal(figureBody(st({link: 'away'})), 0.45, 'asleep body dimmed');
    equal(figureBody(st({link: 'unpaired'})), 0.25, 'not paired: fainter');
    equal(figureBody(null), 0.25, 'helper not running: faint');
}

report();
