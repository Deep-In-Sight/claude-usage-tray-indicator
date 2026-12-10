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

function batteryLine(s) {
    const pct = s.battery_pct ?? -1;
    if (pct < 0)
        return s.on_usb ? 'Battery unknown · on USB' : 'Battery unknown';
    let how = 'on battery';
    if (s.on_usb)
        how = s.charged ? 'charged' : s.charging ? 'charging' : 'on USB';
    return `Battery ${pct}% · ${how}`;
}

function stateLine(s) {
    const power = (s.power || 'awake').replace(/_/g, ' ');
    const mode = s.mode === 'standalone' ? 'standalone' : 'BLE';
    return `State ${power} · ${mode} mode`;
}

/** The card's Clawd block: {title, lines, showPair}. `status` is the helper's Status dict or null. */
export function clawdBlock(status, now = new Date()) {
    void now;
    if (!status)
        return {title: 'Clawd link not running', lines: [], showPair: false};
    switch (status.link) {
    case 'connected': {
        const age = status.last_usage_age_s ?? -1;
        return {
            title: 'Clawd connected',
            lines: [batteryLine(status), stateLine(status),
                age < 0 ? 'No numbers on Clawd yet' : `Showing numbers from ${formatAge(age)}`],
            showPair: false,
        };
    }
    case 'unpaired':
        return {
            title: 'Clawd not paired',
            lines: ["Hold Clawd's head ~6 s until its eyes turn purple, then click Pair."],
            showPair: true,
        };
    case 'pairing':
        return {title: 'Pairing…', lines: [], showPair: false};
    default: {   // away, connecting, paused
        let seen = 'Not seen yet';
        if (status.last_seen > 0) {
            seen = `Last seen ${formatClock(new Date(status.last_seen * 1000))}`;
            if ((status.battery_pct ?? -1) >= 0)
                seen += ` · battery ${status.battery_pct}%`;
        }
        return {title: 'Clawd asleep', lines: [seen, 'Pat its head to wake it'], showPair: false};
    }
    }
}
