// Clawd (the desk gadget) helpers: the card's Clawd block, the top-bar dot and
// the PushUsage arguments for the clawd-link helper. No gi imports here, so
// tests/test_clawd.js can exercise this with plain gjs.

import {SIGN_IN_EXPIRED, formatAge, formatClock} from './usage.js';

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

function stateText(s) {
    const power = (s.power || 'awake').replace(/_/g, ' ');
    const mode = s.mode === 'standalone' ? 'standalone' : 'BLE';
    return `${power} · ${mode} mode`;
}

/**
 * The card's Clawd block, as in the mockup: a heading with a status pill
 * (kind 'ok' green | 'off' grey | 'warn' orange), key/value rows (a row may
 * carry a battery icon name) and a dim hint under the values. `status` is the
 * helper's Status dict or null.
 */
export function clawdBlock(status, now = new Date()) {
    void now;
    const none = {title: 'Clawd', pill: null, rows: [], hint: '', showPair: false};
    if (!status)
        return {...none, title: 'Clawd link not running'};
    switch (status.link) {
    case 'connected': {
        const age = status.last_usage_age_s ?? -1;
        return {
            ...none, title: 'Clawd', pill: {text: 'connected', kind: 'ok'},
            rows: [
                {key: 'Battery', value: batteryText(status), icon: batteryIcon(status)},
                {key: 'State', value: stateText(status)},
                {key: 'Showing', value: age < 0 ? 'no numbers yet' : `numbers from ${formatAge(age)}`},
            ],
        };
    }
    case 'unpaired':
        return {
            ...none, title: 'Clawd', pill: {text: 'not paired', kind: 'off'},
            hint: "Hold Clawd's head ~6 s until its eyes turn purple, then click Pair.",
            showPair: true,
        };
    case 'pairing':
        return {...none, title: 'Clawd', pill: {text: 'pairing', kind: 'warn'}};
    default: {   // away, connecting, paused
        let seen = 'not seen yet';
        if (status.last_seen > 0) {
            seen = formatClock(new Date(status.last_seen * 1000));
            if ((status.battery_pct ?? -1) >= 0)
                seen += ` · battery ${status.battery_pct}%`;
        }
        return {
            ...none, title: 'Clawd', pill: {text: 'asleep', kind: 'off'},
            rows: [{key: 'Last seen', value: seen}], hint: 'Pat its head to wake it',
        };
    }
    }
}
