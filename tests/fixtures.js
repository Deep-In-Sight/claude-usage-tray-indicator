// Shared test data for tests/test_usage.js and tests/test_clawd.js.

// Trimmed copy of a real reply from the usage endpoint.
export const SAMPLE = {
    seven_day: {utilization: 71.0, resets_at: '2026-11-21T16:00:00.113116+00:00'},
    limits: [
        {
            kind: 'weekly_all', group: 'weekly', percent: 71, severity: 'normal',
            resets_at: '2026-11-21T16:00:00.113116+00:00', scope: null,
        },
        {
            kind: 'weekly_scoped', group: 'weekly', percent: 76, severity: 'warning',
            resets_at: '2026-11-21T16:00:00.113280+00:00',
            scope: {model: {id: null, display_name: 'Fable'}, surface: null},
        },
    ],
};

let failures = 0;
let checks = 0;

export function equal(actual, expected, what) {
    checks++;
    if (JSON.stringify(actual) !== JSON.stringify(expected)) {
        failures++;
        printerr(`FAIL ${what}: got ${JSON.stringify(actual)}, expected ${JSON.stringify(expected)}`);
    }
}

export function report() {
    print(`${checks - failures}/${checks} checks passed`);
    if (failures)
        imports.system.exit(1);
}
