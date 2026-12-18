// Unit tests for the data and text helpers (no shell, no network).
//
// Run from the repo:  gjs -m tests/test_usage.js

import {
    barFraction, formatAge, formatPercent, formatReset, formatUpdated, levelOf, panelParts, parseLimits,
    parseTime,
} from '../claude-usage@localhost/usage.js';

import {SAMPLE, equal, report} from './fixtures.js';

// -- parsing
{
    const {weekly, scoped} = parseLimits(SAMPLE);
    equal(weekly.percent, 71, 'weekly percent');
    equal(levelOf(weekly), 'normal', 'weekly level');
    equal(scoped.percent, 76, 'Fable percent');
    equal(scoped.label, 'Fable', 'Fable label');
    equal(levelOf(scoped), 'warning', 'Fable level follows the API warning');
    equal(scoped.resetsAt.toISOString(), '2026-11-21T16:00:00.113Z', 'microsecond timestamp parses');
}
{
    const other = {...SAMPLE.limits[1], scope: {model: {display_name: 'Opus'}}};
    const {scoped} = parseLimits({limits: [other]});
    equal(scoped.percent, null, 'another model does not fill the Fable bar');
    equal(levelOf(scoped), 'none', 'missing limit has level none');
}
{
    const {weekly, scoped} = parseLimits({seven_day: SAMPLE.seven_day, limits: null});
    equal(weekly.percent, 71, 'falls back to seven_day without a limits list');
    equal(weekly.resetsAt !== null, true, 'fallback keeps the reset time');
    equal(scoped.percent, null, 'fallback has no Fable data');
}
{
    const {weekly} = parseLimits({});
    equal(weekly.percent, null, 'empty payload is no data');
    equal(formatPercent(weekly.percent), '–%', 'no data shows a dash');
    equal(parseLimits(null).weekly.percent, null, 'null payload does not throw');
    equal(parseLimits({limits: [null, {kind: 'weekly_scoped', scope: null},
        {kind: 'weekly_scoped', scope: {model: {display_name: null}}}]}).scoped.percent,
    null, 'null entries and null scopes are skipped');
    equal(parseTime('not a date'), null, 'bad timestamp is null');
    equal(parseTime(undefined), null, 'missing timestamp is null');
}

// -- levels
{
    const at = (percent, severity = 'normal') => levelOf({percent, severity});
    equal(at(10), 'normal', '10% normal');
    equal(at(75), 'warning', '75% warning');
    equal(at(40, 'warning'), 'warning', 'API warning at 40%');
    equal(at(90), 'critical', '90% critical');
    equal(at(130), 'critical', 'over 100% critical');
}

// -- top bar numbers
{
    equal(panelParts(parseLimits(SAMPLE)),
        [{text: '71%', level: 'normal'}, {text: '76%', level: 'warning'}],
        'top bar: weekly, then Fable, each with its own level');
    equal(panelParts(parseLimits({seven_day: SAMPLE.seven_day})), [{text: '71%', level: 'normal'}],
        'top bar: no Fable number when the reply has none');
    equal(panelParts(parseLimits({})), [{text: '–%', level: 'none'}],
        'top bar: no data is a single dash');
}

// -- bars and text
{
    equal(barFraction(null), 0, 'no data fills nothing');
    equal(barFraction(50), 0.5, 'half');
    equal(barFraction(250), 1, 'clamped above');
    equal(barFraction(-5), 0, 'clamped below');
    equal(formatPercent(71.4), '71%', 'percent is rounded');
}
{
    // Local-time dates, so the expectations hold in any timezone.
    const now = new Date(2026, 10, 20, 19, 0, 0);                   // Fri 19:00
    const plus = minutes => new Date(now.getTime() + minutes * 60000);
    equal(formatReset(plus(30 * 60), now), 'Resets Sun 01:00 · in 1d 6h', 'days and hours');
    equal(formatReset(plus(5 * 60 + 12), now), 'Resets Sat 00:12 · in 5h 12m', 'hours and minutes');
    equal(formatReset(plus(7), now), 'Resets Fri 19:07 · in 7m', 'minutes');
    equal(formatReset(new Date(plus(30 * 60).getTime() - 100), now),
        'Resets Sun 01:00 · in 1d 6h', 'jitter just before the minute is rounded');
    equal(formatReset(null, now), 'No reset time reported', 'no reset time');
    equal(formatReset(plus(-3), now).startsWith('Reset due'), true, 'past reset');

    equal(formatUpdated(plus(-40), now), 'Updated 18:20', 'updated earlier today');
    equal(formatUpdated(plus(-20 * 60), now), 'Updated Thu 23:00', 'updated yesterday names the day');
}

// -- age of numbers (Clawd block)
{
    equal(formatAge(0), 'just now', 'zero seconds');
    equal(formatAge(59), 'just now', 'under a minute');
    equal(formatAge(120), '2 min ago', 'two minutes');
    equal(formatAge(3599), '59 min ago', 'just under an hour');
    equal(formatAge(7200), '2 h ago', 'two hours');
    equal(formatAge(3 * 86400 + 5), '3 d ago', 'three days');
}

report();
