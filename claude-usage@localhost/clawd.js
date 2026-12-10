// Clawd (the desk gadget) helpers: the card's Clawd block, the top-bar dot and
// the PushUsage arguments for the clawd-link helper. No gi imports here, so
// tests/test_clawd.js can exercise this with plain gjs.

import {SIGN_IN_EXPIRED, formatAge, formatClock, formatPercent, formatReset} from './usage.js';

const REFRESH_GAP_MS = 60000;   // Clawd's tap fetches only if the last fetch is this old

/** 'ok' | 'signed_out' | 'unreachable', from the extension's error note. */
export function accountStateOf(error) {
    if (error === null || error === undefined)
        return 'ok';
    if (error === SIGN_IN_EXPIRED || String(error).startsWith('Not signed in'))
        return 'signed_out';
    return 'unreachable';
}

function seconds(date) {
    return date ? Math.round(date.getTime() / 1000) : 0;
}

/**
 * Arguments for org.clawd.Link1.PushUsage (dxbdxsu), or null when there is
 * nothing to send yet. Signed out before any numbers: zeros with 'signed_out'
 * (Clawd keeps its last numbers and only changes its eyes).
 */
export function usageArgs(limits, lastOkS, error, nowS) {
    const account = accountStateOf(error);
    if (!lastOkS) {
        if (account !== 'signed_out')
            return null;
        return [0, 0, false, 0, 0, account, 0];
    }
    const {weekly, scoped} = limits;
    const fable = scoped.percent !== null;
    return [
        weekly.percent ?? 0, seconds(weekly.resetsAt),
        fable, fable ? scoped.percent : 0, fable ? seconds(scoped.resetsAt) : 0,
        account, Math.max(0, Math.round(nowS - lastOkS)),
    ];
}

/**
 * Whether a refresh request from Clawd should fetch now: the last fetch is at
 * least 60 s old and no rate-limit back-off is running (retryAtMs: when the
 * back-off ends, 0 when there is none).
 */
export function shouldFetchOnRequest(lastQueryMs, nowMs, retryAtMs = 0) {
    return nowMs - lastQueryMs >= REFRESH_GAP_MS && nowMs >= retryAtMs;
}

/** Top-bar dot: 'connected' | 'away' | null (no helper, or nothing paired). */
export function linkDot(status) {
    if (!status || !status.link || status.link === 'unpaired')
        return null;
    return status.link === 'connected' ? 'connected' : 'away';
}

/** GNOME symbolic icon for the battery: level in steps of 10, 'missing' when unknown. */
export function batteryIcon(s) {
    const pct = s.battery_pct ?? -1;
    if (pct < 0)
        return 'battery-missing-symbolic';
    const level = Math.min(100, Math.round(pct / 10) * 10);
    if (s.on_usb && s.charged)
        return 'battery-level-100-charged-symbolic';
    if (s.on_usb && s.charging)
        return `battery-level-${level}-charging-symbolic`;
    return `battery-level-${level}-symbolic`;
}

function batteryText(s) {
    const pct = s.battery_pct ?? -1;
    if (pct < 0)
        return s.on_usb ? 'unknown · on USB' : 'unknown';
    let how = 'on battery';
    if (s.on_usb)
        how = s.charged ? 'charged' : s.charging ? 'charging' : 'on USB';
    return `${pct}% · ${how}`;
}

/** m:ss */
function clockLeft(seconds) {
    return `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')}`;
}

function stateText(s) {
    const power = (s.power || 'awake').replace(/_/g, ' ');
    const mode = s.mode === 'standalone' ? 'standalone' : 'BLE';
    return `${power} · ${mode} mode`;
}

/** One usage line under the Clawd figure: 'All models 45% · resets Mon 09:00' as parts. */
function usageLine(name, limit, now) {
    // formatReset reads 'Resets Mon 09:00 · in 3d 2h'; this line keeps only the first part.
    const reset = formatReset(limit.resetsAt, now).split(' · in ')[0];
    return {
        name, percent: formatPercent(limit.percent),
        reset: reset.charAt(0).toLowerCase() + reset.slice(1),
    };
}

/** The two usage lines; the Fable line is omitted when there is no such limit. */
export function usageLines(limits, now = new Date()) {
    if (!limits || limits.weekly.percent === null)
        return [];
    const lines = [usageLine('All models', limits.weekly, now)];
    if (limits.scoped.percent !== null)
        lines.push(usageLine(limits.scoped.label, limits.scoped, now));
    return lines;
}

/**
 * Which parts of the card show. Clawd connected: the weekly header row stays,
 * the per-limit bars go and the numbers move to the Clawd section's usage
 * lines. Any other state (asleep, not paired, helper not running), or no
 * numbers yet: the weekly bars show as usual and there are no usage lines.
 */
export function cardLayout(status, limits, now = new Date()) {
    const lines = status?.link === 'connected' ? usageLines(limits, now) : [];
    return {weeklyBars: lines.length === 0, usageLines: lines};
}

// -- The big Clawd mirror -------------------------------------------------------

export const FRAME_LEN = 66;        // 22 x RGB: eye_l, eye_r, top 1-10, bottom 1-10
const BODY_OPACITY = {connected: 1, asleep: 0.45, unpaired: 0.25};

/**
 * LED colours from a frame (66 bytes, as Clawd sends it: full-scale colours
 * before its global brightness step, so they are drawn as they are). Returns
 * 22 entries, [r, g, b] (0-255) or null for an LED that is off; an empty or
 * malformed frame gives all null.
 */
export function frameLeds(frame) {
    if (!frame || frame.length !== FRAME_LEN)
        return Array(22).fill(null);
    const leds = [];
    for (let i = 0; i < 22; i++) {
        const rgb = [frame[i * 3], frame[i * 3 + 1], frame[i * 3 + 2]];
        leds.push(rgb[0] + rgb[1] + rgb[2] === 0 ? null : rgb);
    }
    return leds;
}

/** How the figure looks for a Clawd block: body opacity by link state. */
export function figureBody(status) {
    if (!status)
        return BODY_OPACITY.unpaired;
    if (status.link === 'connected')
        return BODY_OPACITY.connected;
    return status.link === 'unpaired' ? BODY_OPACITY.unpaired : BODY_OPACITY.asleep;
}

export const FIGURE_SIZE = {w: 96, h: 72};      // drawing units; the widget scales it

/**
 * The figure as a list of filled rounded rectangles in drawing units (96 x 72),
 * painted in order. `leds`: 22 entries from frameLeds (all null = LEDs
 * off); `body`: opacity of the body, 0-1. Proportions as in clawd.svg and the
 * approved mockup: body, two arms, four legs, two eye windows and a dark chest
 * frame holding the two 10-segment bars. No outline.
 */
export function figureShapes(leds, body) {
    const shapes = [];
    const rect = (kind, x, y, w, h, r, color) => shapes.push({kind, x, y, w, h, r, color});
    const terra = [217, 119, 87, body];
    rect('body', 10, 0, 76, 56, 2, terra);
    rect('arm_l', 0, 18, 10, 16, 0, terra);
    rect('arm_r', 86, 18, 10, 16, 0, terra);
    for (const x of [14, 30, 58, 74])
        rect('leg', x, 56, 8, 16, 0, terra);
    ['eye_l', 'eye_r'].forEach((kind, i) => {
        const x = i === 0 ? 26 : 62;
        const c = leds[i];
        if (c) {
            rect(`${kind}_glow`, x - 2, 4, 12, 16, 3, [...c, 0.35]);
            rect(kind, x, 6, 8, 12, 1, [...c, 1]);
        } else {
            rect(kind, x, 6, 8, 12, 1, [28, 20, 16, body]);
        }
    });
    rect('chest', 16, 24, 64, 27, 2, [31, 26, 24, Math.max(body, 0.6)]);
    [['top', 27, 2], ['bottom', 39, 12]].forEach(([name, y, first]) => {
        for (let i = 0; i < 10; i++) {
            const x = Math.round((18.5 + i * 6.05) * 100) / 100;
            const c = leds[first + i];
            rect(`${name}_${i + 1}_bg`, x, y, 5.1, 9, 1, [58, 46, 42, 1]);
            if (!c)
                continue;
            if (Math.max(...c) >= 153)
                rect(`${name}_${i + 1}_glow`, x - 1, y - 1, 7.1, 11, 2, [...c, 0.18]);
            rect(`${name}_${i + 1}`, x, y, 5.1, 9, 1, [...c, 1]);
        }
    });
    return shapes;
}

/**
 * Not-connected states by the helper's away_reason ("" or unknown, e.g. never
 * connected yet or an older helper: out of reach). Blue = Clawd is fine and
 * busy elsewhere, grey = nothing to do but wait or wake it.
 */
export const AWAY_STATES = {
    asleep: {pill: 'asleep', kind: 'off', hint: 'Tap Clawd to wake it'},
    standalone: {pill: 'on Wi-Fi', kind: 'info', hint: 'Clawd is fetching usage itself'},
    setup: {pill: 'in setup', kind: 'info', hint: "Clawd's setup hotspot is open"},
    restarting: {pill: 'restarting', kind: 'off', hint: 'Restarting, back in a moment'},
    out_of_reach: {pill: 'out of reach', kind: 'off', hint: 'Off, out of battery or too far away'},
};

/** The grey line under "Pair Clawd" after Pair() failed; reply = the helper's text. */
export function pairFailNote(reply) {
    return `Pairing failed: ${String(reply).replace(/[.\s]+$/, '')}. Try again.`;
}

/**
 * The card's Clawd block, as in the mockup: a heading with a status pill
 * (kind 'ok' green | 'off' grey | 'warn' orange), key/value rows (a row may
 * carry a battery icon name) and a dim hint under the values. `status` is the
 * helper's Status dict or null. A connected Clawd with its pairing window open
 * (pairing_left_s > 0, counted down by elapsedS seconds since the status
 * arrived) shows a purple "pairing" pill and the time left, no Pair item.
 * pairTapped (not paired, Pair just tapped) shows the first-pairing card before the helper says so.
 * showBlock false (not paired): only the Pair button shows, no figure, pill or rows.
 */
export function clawdBlock(status, now = new Date(), elapsedS = 0, pairTapped = false) {
    void now;
    const none = {title: 'Clawd', pill: null, rows: [], hint: '', showPair: false, showBlock: true};
    if (!status)
        return {...none, title: 'Clawd link not running'};
    switch (status.link) {
    case 'connected': {
        const age = status.last_usage_age_s ?? -1;
        const left = Math.max(0, (status.pairing_left_s ?? 0) - Math.floor(elapsedS));
        return {
            ...none, title: 'Clawd',
            pill: left > 0 ? {text: 'pairing', kind: 'pair'} : {text: 'connected', kind: 'ok'},
            rows: [
                {key: 'Battery', value: batteryText(status), icon: batteryIcon(status)},
                {key: 'State', value: left > 0 ? `pairing window · ${clockLeft(left)} left` : stateText(status)},
                {key: 'Showing', value: age < 0 ? 'no numbers yet' : `numbers from ${formatAge(age)}`},
            ],
        };
    }
    case 'unpaired':
        if (pairTapped)     // "Pair Clawd" was just tapped: show the first-pairing card at once
            return clawdBlock({...status, link: 'pairing'}, now);
        // Nothing to show until paired: the whole Clawd section is the Pair button.
        return {...none, showBlock: false, showPair: true};
    case 'pairing':
        // First pairing: no data yet, no second Pair button.
        return {
            ...none, title: 'Clawd', pill: {text: 'pairing', kind: 'pair'},
            hint: "Hold Clawd's head for 6 seconds",
        };
    default: {   // away, connecting, paused: why Clawd is gone, from the helper's away_reason
        let seen = 'not seen yet';
        if (status.last_seen > 0) {
            seen = formatClock(new Date(status.last_seen * 1000));
            if ((status.battery_pct ?? -1) >= 0)
                seen += ` · battery ${status.battery_pct}%`;
        }
        if (status.link === 'connecting' && !(status.last_seen > 0)) {   // fresh start, not seen yet
            return {...none, title: 'Clawd', pill: {text: 'Connecting…', kind: 'off'},
                rows: [{key: 'Last seen', value: seen}]};
        }
        const gone = AWAY_STATES[status.away_reason] ?? AWAY_STATES.out_of_reach;
        return {
            ...none, title: 'Clawd', pill: {text: gone.pill, kind: gone.kind},
            rows: [{key: 'Last seen', value: seen}], hint: gone.hint,
        };
    }
    }
}
