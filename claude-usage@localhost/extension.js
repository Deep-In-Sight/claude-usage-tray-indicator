// Claude Usage: weekly plan usage in the GNOME top bar.
//
// Top bar: the Claude Code robot, a ring gauge and the weekly (all models)
// percentage, refreshed every 5 minutes. Click: a card with two bars, weekly
// usage for all models and for one model (Fable), each with its reset time,
// and a Quit item. Opening the card queries fresh numbers straight away.
//
// The card always shows the last successful query: a failed one (offline,
// rate limited, sign-in expired) leaves the numbers in place and only adds a
// small note. The last good reply is also kept on disk, so it is there right
// after a login or restart.
//
// Data comes from the account-usage endpoint Claude Code's `/usage` reads,
// called with the OAuth access token Claude Code keeps in
// ~/.claude/.credentials.json. One reply carries both limits. The token is
// only read, never refreshed or written (refreshing would race with Claude
// Code and could sign it out).
//
// Account menu: switches between the Claude logins saved by claude-switch
// (~/.local/bin/claude-switch, logins in ~/.claude/accounts/). Running Claude
// Code sessions keep the account they started with.

import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import GObject from 'gi://GObject';
import Soup from 'gi://Soup';
import St from 'gi://St';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

import {
    SIGN_IN_EXPIRED, barFraction, formatPercent, formatReset, formatUpdated, levelOf, parseLimits,
} from './usage.js';
import {
    FIGURE_SIZE, cardLayout, clawdBlock, pairFailNote, figureBody, figureShapes, frameLeds, linkDot,
    shouldFetchOnRequest, usageArgs,
} from './clawd.js';

const USAGE_URL = 'https://api.anthropic.com/api/oauth/usage';
// Background refresh. The endpoint is rate limited per account, measured at
// roughly 30 accepted requests per rolling hour, shared with Claude Code's
// own `/usage`; Claude Code itself rereads at most every 5 minutes. Polling
// every minute got about every second request refused (HTTP 429), so stay at
// 5 minutes and let opening the card fetch fresh numbers on demand.
const POLL_SECONDS = 300;
const BACKOFF_SECONDS = 120;        // after a 429: 2, 4, 8, then 10 minutes
const MAX_BACKOFF_SECONDS = 600;
const MIN_QUERY_GAP_MS = 10000;     // opening the card again this soon does not re-query
const STALE_AFTER_SECONDS = 900;    // flag the panel number once it is this old
const BAR_WIDTH = 320;
const DIM_OPACITY = 150;            // secondary text, works on light and dark themes

// Ring colours on the top bar, by level.
const RING_RGB = {
    none: [0.60, 0.60, 0.60],
    normal: [0.95, 0.95, 0.95],
    warning: [0.96, 0.76, 0.07],
    critical: [0.96, 0.38, 0.32],
};

const HOME = GLib.get_home_dir();
const ACCOUNTS_DIR = GLib.build_filenamev([HOME, '.claude', 'accounts']);
const SWITCH_COMMAND = GLib.build_filenamev([HOME, '.local', 'bin', 'claude-switch']);
const CREDENTIALS_SUFFIX = '.credentials.json';

// clawd-link helper (session bus), see clawd-link/ and clawd.js.
const CLAWD_NAME = 'org.clawd.Link';
const CLAWD_PATH = '/org/clawd/Link';
const CLAWD_IFACE = 'org.clawd.Link1';
const FIGURE_WIDTH = 80;            // big Clawd, 96 x 72 drawing units scaled to this (3 text rows tall)
const FIGURE_HEIGHT = 60;
const PAIR_TIMEOUT_MS = 150000;     // Pair() scans and bonds: well over the 25 s default

function isCancelled(error) {
    return error instanceof GLib.Error &&
        error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED);
}

const UsageIndicator = GObject.registerClass(
class UsageIndicator extends PanelMenu.Button {
    _init(extension) {
        super._init(0.5, 'Claude usage');

        this._credentials = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_home_dir(), '.claude', '.credentials.json']));
        // The last successful reply, kept across restarts.
        this._cache = Gio.File.new_for_path(
            GLib.build_filenamev([GLib.get_user_cache_dir(), 'claude-usage', 'last.json']));
        this._limits = parseLimits({});
        this._lastOk = 0;       // seconds since epoch of the last successful query
        this._lastQuery = 0;    // ms since epoch of the last query attempt
        this._querying = false;
        this._error = null;
        this._rateLimited = 0;  // consecutive HTTP 429 replies
        this._retryAt = 0;      // ms since epoch: end of a 429 back-off, 0 when none
        this._timerId = 0;
        this._generation = 0;   // bumped on an account switch: older replies are dropped
        this._cancellable = new Gio.Cancellable();
        this._session = new Soup.Session({timeout: 20, user_agent: 'claude-usage-indicator/2.0'});

        // Clawd, the Claude Code mascot: (c) Anthropic PBC, see README.
        const robot = Gio.FileIcon.new(extension.dir.get_child('clawd.svg'));

        // -- top bar
        const box = new St.BoxLayout({style_class: 'claude-usage-panel'});
        // The icon with Clawd's link dot overlaid on its lower right corner.
        const iconBin = new St.Widget({
            layout_manager: new Clutter.BinLayout(),
            y_align: Clutter.ActorAlign.CENTER,
        });
        iconBin.add_child(new St.Icon({
            gicon: robot,
            style_class: 'claude-usage-panel-icon',
        }));
        this._dot = new St.Widget({
            style_class: 'claude-usage-dot',
            x_expand: true,
            y_expand: true,
            x_align: Clutter.ActorAlign.END,
            y_align: Clutter.ActorAlign.END,
            visible: false,
        });
        iconBin.add_child(this._dot);
        box.add_child(iconBin);
        this._ring = new St.DrawingArea({
            style_class: 'claude-usage-ring',
            y_align: Clutter.ActorAlign.CENTER,
        });
        this._ring.connect('repaint', area => this._drawRing(area));
        box.add_child(this._ring);
        this._label = new St.Label({y_align: Clutter.ActorAlign.CENTER});
        box.add_child(this._label);
        this.add_child(box);

        // -- popup card
        const card = new St.BoxLayout({vertical: true, style_class: 'claude-usage-card'});
        const header = new St.BoxLayout({style_class: 'claude-usage-header'});
        this._title = new St.Label({
            text: 'Weekly usage',
            style_class: 'claude-usage-title',
            x_expand: true,
            y_align: Clutter.ActorAlign.CENTER,
        });
        header.add_child(this._title);
        this._updated = new St.Label({
            style_class: 'claude-usage-small',
            opacity: DIM_OPACITY,
            y_align: Clutter.ActorAlign.CENTER,
        });
        header.add_child(this._updated);
        card.add_child(header);

        this._rows = [this._addRow(card), this._addRow(card)];

        // Why the latest query failed, if it did. Deliberately quiet: the
        // numbers above stay, this only explains their age.
        this._note = new St.Label({
            style_class: 'claude-usage-small',
            opacity: DIM_OPACITY,
            visible: false,
        });
        this._note.clutter_text.line_wrap = true;
        card.add_child(this._note);
        this.menu.box.add_child(card);

        // -- Clawd block: status from the clawd-link helper
        this._clawdSep = new PopupMenu.PopupSeparatorMenuItem();
        this.menu.addMenuItem(this._clawdSep);
        this._clawdBox = new St.BoxLayout({vertical: true, style_class: 'claude-usage-clawd',
            width: BAR_WIDTH + 24});     // as wide as the card: long hints wrap, never widen the menu
        // Figure on the left, status pill and info rows on its right.
        const clawdTop = new St.BoxLayout({style_class: 'claude-usage-clawd-top'});
        this._figure = new St.DrawingArea({
            style_class: 'claude-usage-figure', width: FIGURE_WIDTH, height: FIGURE_HEIGHT,
            y_align: Clutter.ActorAlign.START,
        });
        this._figure.connect('repaint', area => this._drawFigure(area));
        clawdTop.add_child(this._figure);
        const clawdInfo = new St.BoxLayout({vertical: true, x_expand: true,
            style_class: 'claude-usage-clawd-info'});
        clawdTop.add_child(clawdInfo);
        this._clawdBox.add_child(clawdTop);
        const clawdHead = new St.BoxLayout({style_class: 'claude-usage-clawd-head'});
        this._clawdTitle = new St.Label({style_class: 'claude-usage-name', y_align: Clutter.ActorAlign.CENTER});
        clawdHead.add_child(this._clawdTitle);
        this._clawdPill = new St.Label({style_class: 'claude-usage-pill', y_align: Clutter.ActorAlign.CENTER});
        clawdHead.add_child(this._clawdPill);
        clawdInfo.add_child(clawdHead);
        this._clawdRows = new St.BoxLayout({vertical: true, style_class: 'claude-usage-clawd-rows'});
        clawdInfo.add_child(this._clawdRows);
        this._clawdLines = new St.Label({style_class: 'claude-usage-small claude-usage-clawd-hint',
            opacity: DIM_OPACITY});
        this._clawdLines.clutter_text.line_wrap = true;
        clawdInfo.add_child(this._clawdLines);
        // Usage lines (Clawd connected): 'All models  45% · resets Mon 09:00'.
        this._usageBox = new St.BoxLayout({vertical: true, style_class: 'claude-usage-clawd-usage'});
        this._clawdBox.add_child(this._usageBox);
        this.menu.box.add_child(this._clawdBox);
        this._pairItem = new PopupMenu.PopupMenuItem('Pair Clawd');
        // Tapping it must not close the menu: the card switches to "pairing" and a
        // failure is shown right under the button.
        this._pairItem.activate = () => this._clawdPair();
        this.menu.addMenuItem(this._pairItem);
        this._pairNote = new PopupMenu.PopupMenuItem('', {reactive: false, can_focus: false});
        this._pairNote.label.add_style_class_name('claude-usage-small');
        this._pairNote.label.opacity = DIM_OPACITY;
        this._pairNote.visible = false;
        this.menu.addMenuItem(this._pairNote);
        this._pairTapped = false;   // Pair Clawd tapped, reply not in yet
        this._clawdStatus = null;   // the helper's Status dict, null while it is not running
        this._clawdNote = null;     // reply of the last Pair() call
        this._clawdProxy = null;
        this._clawdSignals = [];
        this._clawdStatusAt = 0;    // ms: when the Status above arrived
        this._pairTimer = 0;
        this._frame = null;         // latest LED frame (Uint8Array of 66), null when unknown
        this._leds = Array(22).fill(null);

        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._accountMenu = new PopupMenu.PopupSubMenuMenuItem('Account');
        this.menu.addMenuItem(this._accountMenu);
        this._quitItem = new PopupMenu.PopupMenuItem('Quit');
        this._quitItem.connect('activate', () => this._quit(extension.uuid));
        this.menu.addMenuItem(this._quitItem);

        this.menu.connect('open-state-changed', (_menu, open) => {
            if (!open) {
                this._clawdNote = null;     // a failure note lasts until the next tap or menu close
                this._render();
                return;
            }
            this._growBars();
            this._loadAccounts();
            this._queryNow();
        });

        this._render();
        this._loadAccounts();
        this._loadCache();
        this._query();
        this._clawdConnect();
    }

    // -- Clawd (clawd-link helper on the session bus). All calls are async and
    // every callback is guarded: a helper fault must never reach the shell.

    _clawdConnect() {
        Gio.DBusProxy.new_for_bus(Gio.BusType.SESSION, Gio.DBusProxyFlags.DO_NOT_AUTO_START, null,
            CLAWD_NAME, CLAWD_PATH, CLAWD_IFACE, this._cancellable, (_o, result) => {
                try {
                    const proxy = Gio.DBusProxy.new_for_bus_finish(result);
                    if (this._cancellable.is_cancelled())
                        return;
                    this._clawdProxy = proxy;
                    this._clawdSignals = [
                        proxy.connect('notify::g-name-owner', () => this._clawdGuard(() => {
                            this._clawdReadStatus();
                            // Helper (re)started: give it the numbers we have.
                            if (proxy.g_name_owner)
                                this._clawdPush();
                        })),
                        proxy.connect('g-properties-changed',
                            () => this._clawdGuard(() => this._clawdReadStatus())),
                        proxy.connect('g-signal', (_p, _sender, name, params) => this._clawdGuard(() => {
                            if (name === 'StatusChanged') {
                                this._setClawdStatus(params.recursiveUnpack()[0]);
                                this._render();
                            } else if (name === 'FrameChanged') {
                                this._setFrame(params.recursiveUnpack()[0]);
                            } else if (name === 'RefreshRequested' &&
                                       shouldFetchOnRequest(this._lastQuery, Date.now(), this._retryAt)) {
                                this._query();
                            }
                        })),
                    ];
                    this._clawdReadStatus();
                    this._clawdPush();
                } catch (e) {
                    if (!isCancelled(e))
                        console.warn(`Claude Usage: Clawd link unavailable: ${e.message}`);
                }
            });
    }

    _clawdGuard(fn) {
        try {
            fn();
        } catch (e) {
            console.warn(`Claude Usage: Clawd link: ${e.message}`);
        }
    }

    _clawdReadStatus() {
        const proxy = this._clawdProxy;
        let status = null;
        if (proxy?.g_name_owner) {
            const cached = proxy.get_cached_property('Status');
            status = cached ? cached.recursiveUnpack() : {link: 'unpaired'};
        }
        this._setClawdStatus(status);
        if (!status)
            this._clawdNote = null;
        // Frame: empty when unknown or disconnected (also with old firmware).
        const frame = proxy?.g_name_owner ? proxy.get_cached_property('Frame') : null;
        this._setFrame(frame ? frame.recursiveUnpack() : null, false);
        this._render();
    }

    _setClawdStatus(status) {
        this._clawdStatus = status;
        this._clawdStatusAt = Date.now();   // pairing_left_s counts down from here
    }

    /** Re-render every second while a pairing window is open (the countdown). */
    _pairTick() {
        const left = (this._clawdStatus?.link === 'connected' ? this._clawdStatus.pairing_left_s : 0) -
            Math.floor((Date.now() - this._clawdStatusAt) / 1000);
        if (left > 0 && !this._pairTimer) {
            this._pairTimer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 1, () => {
                this._clawdGuard(() => this._render());
                if (this._pairTimer)
                    return GLib.SOURCE_CONTINUE;
                return GLib.SOURCE_REMOVE;
            });
        } else if (left <= 0 && this._pairTimer) {
            GLib.source_remove(this._pairTimer);
            this._pairTimer = 0;
        }
    }

    /** Take a new LED frame (66 bytes, empty/null = none) and redraw the figure. */
    _setFrame(frame, redraw = true) {
        const usable = frame && frame.length === 66 ? frame : null;
        this._frame = usable;
        this._leds = frameLeds(usable);     // full-scale colours: drawn as they are
        if (redraw)
            this._figure.queue_repaint();
    }

    _drawFigure(area) {
        const cr = area.get_context();
        const [w, h] = area.get_surface_size();
        cr.scale(w / FIGURE_SIZE.w, h / FIGURE_SIZE.h);
        // LEDs only mean something while Clawd is connected.
        const leds = this._clawdStatus?.link === 'connected' ? this._leds : Array(22).fill(null);
        for (const s of figureShapes(leds, figureBody(this._clawdStatus))) {
            const [r, g, b, a] = s.color;
            cr.setSourceRGBA(r / 255, g / 255, b / 255, a);
            if (s.r > 0) {
                const x1 = s.x + s.w, y1 = s.y + s.h;
                cr.newSubPath();
                cr.arc(x1 - s.r, s.y + s.r, s.r, -Math.PI / 2, 0);
                cr.arc(x1 - s.r, y1 - s.r, s.r, 0, Math.PI / 2);
                cr.arc(s.x + s.r, y1 - s.r, s.r, Math.PI / 2, Math.PI);
                cr.arc(s.x + s.r, s.y + s.r, s.r, Math.PI, 3 * Math.PI / 2);
                cr.closePath();
            } else {
                cr.rectangle(s.x, s.y, s.w, s.h);
            }
            cr.fill();
        }
        cr.$dispose();
    }

    /** Send the numbers on screen to Clawd (no-op without the helper or numbers). */
    _clawdPush() {
        const proxy = this._clawdProxy;
        if (!proxy?.g_name_owner)
            return;
        const args = usageArgs(this._limits, this._lastOk, this._error, Date.now() / 1000);
        if (!args)
            return;
        proxy.call('PushUsage', new GLib.Variant('(dxbdxsu)', args), Gio.DBusCallFlags.NONE, -1,
            this._cancellable, (p, result) => {
                try {
                    p.call_finish(result);
                } catch (e) {
                    if (!isCancelled(e))
                        console.warn(`Claude Usage: PushUsage failed: ${e.message}`);
                }
            });
    }

    _clawdPair() {
        const proxy = this._clawdProxy;
        if (!proxy?.g_name_owner)
            return;
        this._clawdNote = null;
        this._pairTapped = true;
        this._render();
        proxy.call('Pair', null, Gio.DBusCallFlags.NONE, PAIR_TIMEOUT_MS, this._cancellable,
            (p, result) => {
                this._pairTapped = false;
                try {
                    const reply = p.call_finish(result).recursiveUnpack()[0] || '';
                    this._clawdNote = reply === 'ok' || reply === '' ? null : pairFailNote(reply);
                } catch (e) {
                    if (isCancelled(e))
                        return;
                    if (e instanceof GLib.Error)
                        Gio.DBusError.strip_remote_error(e);
                    this._clawdNote = pairFailNote(e.message);
                }
                this._clawdGuard(() => this._render());
            });
    }

    _renderClawd(layout, now) {
        const block = clawdBlock(this._clawdStatus, now, (Date.now() - this._clawdStatusAt) / 1000,
            this._pairTapped);
        this._usageBox.destroy_all_children();
        this._usageBox.visible = layout.usageLines.length > 0;
        for (const u of layout.usageLines) {
            const row = new St.BoxLayout({style_class: 'claude-usage-clawd-row'});
            row.add_child(new St.Label({text: u.name, style_class: 'claude-usage-clawd-key claude-usage-clawd-usage-key',
                opacity: DIM_OPACITY, y_align: Clutter.ActorAlign.CENTER}));
            row.add_child(new St.Label({text: u.percent, style_class: 'claude-usage-percent',
                y_align: Clutter.ActorAlign.CENTER}));
            row.add_child(new St.Label({text: `· ${u.reset}`, y_align: Clutter.ActorAlign.CENTER}));
            this._usageBox.add_child(row);
        }
        const hint = [block.hint];
        const unpaired = this._clawdStatus?.link === 'unpaired';
        if (this._clawdNote && !unpaired && this._clawdStatus?.link !== 'connected')
            hint.push(this._clawdNote);
        this._pairNote.label.text = this._clawdNote ?? '';
        this._pairNote.visible = unpaired && !this._pairTapped && !!this._clawdNote;
        this._clawdBox.visible = block.showBlock;
        this._clawdTitle.text = block.title;
        this._clawdPill.visible = block.pill !== null;
        for (const cls of ['ok', 'off', 'warn', 'pair', 'info'])
            this._clawdPill.remove_style_class_name(cls);
        if (block.pill) {
            this._clawdPill.text = block.pill.text;
            this._clawdPill.add_style_class_name(block.pill.kind);
        }
        this._clawdRows.destroy_all_children();
        this._clawdRows.visible = block.rows.length > 0;
        for (const r of block.rows) {
            const row = new St.BoxLayout({style_class: 'claude-usage-clawd-row'});
            row.add_child(new St.Label({text: r.key, style_class: 'claude-usage-small claude-usage-clawd-key',
                opacity: DIM_OPACITY, y_align: Clutter.ActorAlign.CENTER}));
            if (r.icon)
                row.add_child(new St.Icon({icon_name: r.icon, style_class: 'claude-usage-clawd-batt',
                    y_align: Clutter.ActorAlign.CENTER}));
            row.add_child(new St.Label({text: r.value, y_align: Clutter.ActorAlign.CENTER}));
            this._clawdRows.add_child(row);
        }
        const lines = hint.filter(l => l);
        this._clawdLines.text = lines.join('\n');
        this._clawdLines.visible = lines.length > 0;
        this._figure.queue_repaint();
        this._pairItem.visible = block.showPair;
        this._clawdSep.visible = block.showBlock;
        this._pairTick();
        const dot = linkDot(this._clawdStatus);
        this._dot.visible = dot !== null;
        for (const cls of ['connected', 'away'])
            this._dot.remove_style_class_name(cls);
        if (dot)
            this._dot.add_style_class_name(dot);
    }

    _addRow(card) {
        const row = new St.BoxLayout({vertical: true, style_class: 'claude-usage-row'});
        const top = new St.BoxLayout();
        const name = new St.Label({style_class: 'claude-usage-name', x_expand: true});
        const percent = new St.Label({style_class: 'claude-usage-percent'});
        top.add_child(name);
        top.add_child(percent);
        const track = new St.Widget({
            style_class: 'claude-usage-track',
            width: BAR_WIDTH,
            x_align: Clutter.ActorAlign.START,
        });
        const fill = new St.Widget({style_class: 'claude-usage-fill'});
        track.add_child(fill);
        const reset = new St.Label({style_class: 'claude-usage-small', opacity: DIM_OPACITY});
        row.add_child(top);
        row.add_child(track);
        row.add_child(reset);
        card.add_child(row);
        return {box: row, name, percent, fill, reset, width: 0};
    }

    // Quit switches the extension off. It stays off, also across restarts,
    // until it is enabled again in the Extensions app or with
    // `gnome-extensions enable claude-usage@localhost`.
    _quit(uuid) {
        // Deferred: disabling destroys this menu, which must not happen while
        // the menu is still handling the click.
        this._quitId = GLib.idle_add(GLib.PRIORITY_DEFAULT, () => {
            this._quitId = 0;
            Main.extensionManager.disableExtension(uuid);
            return GLib.SOURCE_REMOVE;
        });
    }

    // -- accounts (claude-switch)

    _loadAccounts() {
        const dir = Gio.File.new_for_path(ACCOUNTS_DIR);
        dir.get_child('current').load_contents_async(this._cancellable, (file, result) => {
            let current = null;
            try {
                current = new TextDecoder().decode(file.load_contents_finish(result)[1]).trim() || null;
            } catch (e) {
                if (isCancelled(e))
                    return;
            }
            dir.enumerate_children_async('standard::name', Gio.FileQueryInfoFlags.NONE,
                GLib.PRIORITY_DEFAULT, this._cancellable, (d, res) => {
                    let names = [];
                    try {
                        const files = d.enumerate_children_finish(res);
                        for (let info; (info = files.next_file(null));) {
                            const name = info.get_name();
                            if (name.endsWith(CREDENTIALS_SUFFIX))
                                names.push(name.slice(0, -CREDENTIALS_SUFFIX.length));
                        }
                        files.close(null);
                    } catch (e) {
                        if (isCancelled(e))
                            return;
                    }
                    names.sort();
                    this._fillAccountMenu(names, current);
                    this._render();
                });
        });
    }

    _fillAccountMenu(names, current) {
        const sub = this._accountMenu;
        sub.label.text = current ? `Account: ${current}` : 'Account';
        sub.menu.removeAll();
        if (!names.length) {
            const item = new PopupMenu.PopupMenuItem('No saved logins: see claude-switch');
            item.setSensitive(false);
            sub.menu.addMenuItem(item);
            return;
        }
        for (const name of names) {
            const item = new PopupMenu.PopupMenuItem(name);
            item.setOrnament(name === current ? PopupMenu.Ornament.CHECK : PopupMenu.Ornament.NONE);
            if (name !== current)
                item.connect('activate', () => this._switchTo(name));
            sub.menu.addMenuItem(item);
        }
        const hint = new PopupMenu.PopupMenuItem('Open Claude sessions keep their account');
        hint.setSensitive(false);
        sub.menu.addMenuItem(hint);
    }

    _switchTo(name) {
        let proc;
        try {
            proc = Gio.Subprocess.new([SWITCH_COMMAND, name],
                Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE);
        } catch (e) {
            this._error = `Could not run claude-switch: ${e.message}`;
            this._render();
            return;
        }
        proc.communicate_utf8_async(null, this._cancellable, (p, result) => {
            let output = '';
            try {
                [, output] = p.communicate_utf8_finish(result);
            } catch (e) {
                if (isCancelled(e))
                    return;
            }
            if (!p.get_successful()) {
                this._error = `Switch failed: ${(output ?? '').trim() || 'claude-switch error'}`;
                this._render();
                return;
            }
            // New account: drop the old numbers and any query still in flight.
            this._generation++;
            this._querying = false;
            this._limits = parseLimits({});
            this._lastOk = 0;
            this._lastQuery = 0;
            this._rateLimited = 0;
            this._error = null;
            this._loadAccounts();
            this._query();
        });
    }

    // -- the last successful reply, on disk

    _loadCache() {
        this._cache.load_contents_async(this._cancellable, (file, result) => {
            try {
                const [, contents] = file.load_contents_finish(result);
                if (this._cancellable.is_cancelled())
                    return;
                const saved = JSON.parse(new TextDecoder().decode(contents));
                const limits = parseLimits(saved.payload);
                // A query that already succeeded is newer than the file.
                if (this._lastOk || limits.weekly.percent === null ||
                    typeof saved.savedAt !== 'number')
                    return;
                this._limits = limits;
                this._lastOk = saved.savedAt;
                this._render();
            } catch (e) {
                // No file yet, or an unreadable one: start without it.
            }
        });
    }

    _saveCache(payload) {
        const text = JSON.stringify({
            savedAt: this._lastOk,
            payload: {limits: payload.limits ?? null, seven_day: payload.seven_day ?? null},
        });
        try {
            GLib.mkdir_with_parents(this._cache.get_parent().get_path(), 0o700);
        } catch (e) {
            return;
        }
        this._cache.replace_contents_bytes_async(
            new GLib.Bytes(new TextEncoder().encode(text)), null, false,
            Gio.FileCreateFlags.REPLACE_DESTINATION, null, (file, result) => {
                try {
                    file.replace_contents_finish(result);
                } catch (e) {
                    console.warn(`Claude Usage: could not save the last reply: ${e.message}`);
                }
            });
    }

    // -- querying (all async: nothing here may block the shell)

    /** Query right now, unless one is running or just ran. Used when the card opens. */
    _queryNow() {
        if (this._querying || Date.now() - this._lastQuery < MIN_QUERY_GAP_MS)
            return;
        this._query();
    }

    _query() {
        if (this._timerId) {
            GLib.source_remove(this._timerId);
            this._timerId = 0;
        }
        if (this._querying)
            return;
        this._querying = true;
        this._lastQuery = Date.now();
        this._render();     // shows "Updating…" on an open card
        const generation = this._generation;
        this._credentials.load_contents_async(this._cancellable, (file, result) => {
            if (generation !== this._generation)
                return;
            let token;
            try {
                const [, contents] = file.load_contents_finish(result);
                const oauth = JSON.parse(new TextDecoder().decode(contents)).claudeAiOauth;
                token = oauth.accessToken;
                if (!token)
                    throw new Error('no access token');
                if (oauth.expiresAt && oauth.expiresAt <= Date.now()) {
                    this._finish({error: SIGN_IN_EXPIRED});
                    return;
                }
            } catch (e) {
                if (!isCancelled(e))
                    this._finish({error: 'Not signed in: no Claude Code login found'});
                return;
            }
            this._request(token, generation);
        });
    }

    _request(token, generation) {
        const message = Soup.Message.new('GET', USAGE_URL);
        // Never follow a redirect: the token must only ever go to this host.
        message.set_flags(Soup.MessageFlags.NO_REDIRECT);
        message.request_headers.append('Authorization', `Bearer ${token}`);
        message.request_headers.append('anthropic-beta', 'oauth-2025-04-20');
        message.request_headers.append('Accept', 'application/json');
        this._session.send_and_read_async(message, GLib.PRIORITY_DEFAULT, this._cancellable,
            (session, result) => {
                // Whatever goes wrong in here, the next poll must still be
                // scheduled: an escaped exception would freeze the indicator.
                if (generation !== this._generation)
                    return;
                try {
                    this._onReply(session, result, message);
                } catch (e) {
                    if (!isCancelled(e)) {
                        console.error(e);
                        this._finish({error: 'Unexpected error reading usage'});
                    }
                }
            });
    }

    _onReply(session, result, message) {
        let bytes;
        try {
            bytes = session.send_and_read_finish(result);
        } catch (e) {
            if (!isCancelled(e))
                this._finish({error: "Offline: can't reach api.anthropic.com"});
            return;
        }
        // status_code, not get_status(): the latter throws for codes missing
        // from Soup's enum, and 429 is one of them.
        const status = message.status_code;
        if (status === 200) {
            let payload, limits;
            try {
                payload = JSON.parse(new TextDecoder().decode(bytes.get_data()));
                limits = parseLimits(payload);
            } catch {
                limits = null;
            }
            // A reply without the weekly number is not a successful query:
            // it must not replace good numbers with nothing.
            if (!limits || limits.weekly.percent === null)
                this._finish({error: 'Unexpected reply from the usage endpoint'});
            else
                this._finish({limits, payload});
        } else if (status === 401) {
            this._finish({error: SIGN_IN_EXPIRED});
        } else if (status === 429) {
            // Back off further on every consecutive refusal: 2, 4, 8, 10 min.
            this._rateLimited++;
            const retryAfter = Number(message.response_headers.get_one('Retry-After')) || 0;
            this._finish({
                error: 'Rate limited by Anthropic, retrying later',
                delay: Math.min(MAX_BACKOFF_SECONDS,
                    Math.max(BACKOFF_SECONDS * 2 ** (this._rateLimited - 1), retryAfter)),
            });
        } else {
            this._finish({error: `Usage request failed (HTTP ${status})`});
        }
    }

    _finish({limits = null, payload = null, error = null, delay = POLL_SECONDS}) {
        if (this._cancellable.is_cancelled())
            return;
        this._querying = false;
        if (limits) {
            this._limits = limits;
            this._lastOk = Date.now() / 1000;
            this._rateLimited = 0;
            this._saveCache(payload);
        }
        if (error && error !== this._error)
            console.warn(`Claude Usage: ${error}`);
        // Clawd taps must not cut a rate-limit back-off short.
        this._retryAt = error?.startsWith('Rate limited') ? Date.now() + delay * 1000 : 0;
        this._error = error;
        if (this._timerId)
            GLib.source_remove(this._timerId);
        this._timerId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, delay, () => {
            this._timerId = 0;
            this._query();
            return GLib.SOURCE_REMOVE;
        });
        this._render();
        this._clawdPush();
    }

    // -- drawing

    _drawRing(area) {
        const cr = area.get_context();
        const [width, height] = area.get_surface_size();
        const {weekly} = this._limits;
        const line = width * 0.19;
        const radius = Math.min(width, height) / 2 - line / 2 - 0.5;
        cr.setLineWidth(line);
        cr.setSourceRGBA(1, 1, 1, 0.30);
        cr.arc(width / 2, height / 2, radius, 0, 2 * Math.PI);
        cr.stroke();
        const fraction = barFraction(weekly.percent);
        if (fraction > 0) {
            cr.setSourceRGBA(...RING_RGB[levelOf(weekly)], 1);
            const start = -Math.PI / 2;
            cr.arc(width / 2, height / 2, radius, start, start + 2 * Math.PI * fraction);
            cr.stroke();
        }
        cr.$dispose();
    }

    _render() {
        const {weekly, scoped} = this._limits;
        const now = new Date();
        const stale = this._lastOk > 0 && now.getTime() / 1000 - this._lastOk > STALE_AFTER_SECONDS;

        // An old number must not pass as live.
        this._label.text = formatPercent(weekly.percent) + (stale ? ' ⚠' : '');
        this._ring.queue_repaint();

        // Clawd connected: the header stays, the bars give way to the usage lines.
        const layout = cardLayout(this._clawdStatus, this._limits, now);

        [weekly, scoped].forEach((limit, i) => {
            const row = this._rows[i];
            row.box.visible = layout.weeklyBars;
            row.name.text = limit.label;
            row.percent.text = limit.percent === null ? 'no data' : formatPercent(limit.percent);
            row.reset.text = formatReset(limit.resetsAt, now);
            for (const level of ['normal', 'warning', 'critical'])
                row.fill.remove_style_class_name(level);
            row.fill.add_style_class_name(levelOf(limit));
            // Any usage shows at least a dot; none hides the fill.
            const fraction = barFraction(limit.percent);
            const width = fraction > 0 ? Math.max(8, Math.round(BAR_WIDTH * fraction)) : 0;
            row.fill.visible = width > 0;
            if (width === row.width)
                return;
            row.width = width;
            if (this.menu.isOpen) {
                // Glide to the new value, also when it lands mid-animation.
                row.fill.ease({
                    width,
                    duration: 300,
                    mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                });
            } else {
                row.fill.remove_all_transitions();
                row.fill.width = width;
            }
        });

        if (this._querying && this.menu.isOpen)
            this._updated.text = 'Updating…';
        else if (this._lastOk)
            this._updated.text = formatUpdated(new Date(this._lastOk * 1000), now);
        else
            this._updated.text = this._querying ? 'Loading…' : 'No data yet';
        this._note.text = this._error ?? '';
        this._note.visible = this._error !== null;
        this._clawdGuard(() => this._renderClawd(layout, now));
    }

    _growBars() {
        for (const row of this._rows) {
            if (!row.width)
                continue;
            row.fill.remove_all_transitions();
            row.fill.width = 0;
            row.fill.ease({
                width: row.width,
                duration: 450,
                mode: Clutter.AnimationMode.EASE_OUT_CUBIC,
            });
        }
    }

    destroy() {
        for (const id of this._clawdSignals)
            this._clawdProxy?.disconnect(id);
        this._clawdSignals = [];
        this._clawdProxy = null;
        this._cancellable.cancel();
        if (this._pairTimer) {
            GLib.source_remove(this._pairTimer);
            this._pairTimer = 0;
        }
        if (this._timerId) {
            GLib.source_remove(this._timerId);
            this._timerId = 0;
        }
        if (this._quitId) {
            GLib.source_remove(this._quitId);
            this._quitId = 0;
        }
        this._session.abort();
        super.destroy();
    }
});

export default class ClaudeUsageExtension extends Extension {
    enable() {
        this._indicator = new UsageIndicator(this);
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
