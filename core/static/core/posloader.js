/* =====================================================================
   POS loader: animated K8 figure-eight mark. Pair with posloader.css.

   Full-screen overlay (same API as before):
     PosLoader.show(message, subtext)   show the overlay
     PosLoader.hide()                   hide it (calls are counted, so nested use is safe)
     PosLoader.wrap(promise, message)   show while a promise runs, then hide
     PosLoader.markup()                 HTML string of the animated logo, for inline use

   Buttons:
     PosLoader.btn(button, promise)     little logo runs across the button until the promise settles
     PosLoader.watch(options)           automatic: POST/PUT/PATCH/DELETE requests show the logo in the
                                        clicked button; slower requests without a button show the overlay.
                                        options: { buttonDelay: 120, overlayDelay: 900 }   (0 = no overlay)
   Ordinary page navigation does not show the overlay. Non-GET form posts and explicit show() calls still do.
   Set data-loader="Message" to customize a form's loading message.
   Opt a button, link or form out with data-no-loader.
   Tune timing: PosLoader.config.minOverlay / minButton (milliseconds).
   ===================================================================== */
var PosLoader = (function () {
    'use strict';
    var overlay, stageHost, msgEl, subEl, count = 0, shownAt = 0, hideTimer = null, lastFocus = null;
    var config = {
        minOverlay: 1800,                                   // overlay stays at least this long once shown
        minButton: 700,                                     // button mark stays at least this long once shown
        refocus: '#scan, #barcode, [data-scan-input]',      // where focus returns for the cashier
        overlayWatchdog: 45000                              // an automatic overlay never stays longer than this
    };

    /* ---------------- animated logo (overlay and buttons) ---------------- */
    function markup() {
        return '<div class="pl-stage" aria-hidden="true"><svg class="pl-svg" viewBox="0 0 190 210" xmlns="http://www.w3.org/2000/svg">' +
            '<path class="pl-guide" d="M136 62C134 36 114 24 92 24 66 24 52 42 52 64c0 20 16 32 34 40-20 8-36 22-36 44 0 24 18 38 44 38 22 0 40-12 44-36"/>' +
            '<path class="pl-loop" d="M136 62C134 36 114 24 92 24 66 24 52 42 52 64c0 20 16 32 34 40-20 8-36 22-36 44 0 24 18 38 44 38 22 0 40-12 44-36"/>' +
            '<rect class="pl-stem" x="88" y="56" width="14" height="96"/>' +
            '<line class="pl-arm-top" x1="98" y1="102" x2="148" y2="62"/>' +
            '<line class="pl-arm-bottom" x1="98" y1="106" x2="152" y2="154"/>' +
            '</svg></div>';
    }

    /* ---------------- overlay control ---------------- */
    function build() {
        if (overlay) return;
        overlay = document.createElement('div');
        overlay.className = 'pl-overlay';
        overlay.setAttribute('role', 'status');
        overlay.setAttribute('aria-live', 'polite');
        overlay.tabIndex = -1;
        overlay.innerHTML = '<div class="pl-box"><div class="pl-host"></div><p class="pl-msg"></p><p class="pl-sub" hidden></p><div class="pl-bar" aria-hidden="true"></div></div>';
        document.body.appendChild(overlay);
        stageHost = overlay.querySelector('.pl-host');
        msgEl = overlay.querySelector('.pl-msg');
        subEl = overlay.querySelector('.pl-sub');
    }

    // While the overlay is up, swallow keys before any page shortcut sees them (a double F9 cannot post a sale twice)
    document.addEventListener('keydown', function (e) {
        if (count > 0 && overlay && overlay.classList.contains('is-on')) { e.preventDefault(); e.stopImmediatePropagation(); }
    }, true);

    function show(message, sub) {
        build();
        clearTimeout(hideTimer);
        count++;
        msgEl.textContent = message || 'Loading';
        subEl.textContent = sub || '';
        subEl.hidden = !sub;
        overlay.setAttribute('aria-label', msgEl.textContent);
        if (count === 1) {
            lastFocus = document.activeElement;
            shownAt = Date.now();
            stageHost.innerHTML = markup();
            overlay.classList.add('is-on');
            document.body.setAttribute('aria-busy', 'true');
            overlay.focus({ preventScroll: true });
        }
    }

    function hide(force) {
        if (!overlay) return;
        count = force ? 0 : Math.max(0, count - 1);
        if (count > 0) return;
        clearTimeout(hideTimer);
        var wait = force ? 0 : Math.max(0, config.minOverlay - (Date.now() - shownAt));
        hideTimer = setTimeout(function () {
            overlay.classList.remove('is-on');
            document.body.removeAttribute('aria-busy');
            setTimeout(function () { if (!count) stageHost.innerHTML = ''; }, 350);   // stop animating once hidden
            var target = (lastFocus && lastFocus !== document.body && document.contains(lastFocus)) ? lastFocus : document.querySelector(config.refocus);
            if (target && target.focus) target.focus({ preventScroll: true });
        }, wait);
    }

    function wrap(promise, message, sub) {
        show(message, sub);
        return Promise.resolve(promise).then(
            function (v) { hide(); return v; },
            function (e) { hide(); throw e; }
        );
    }

    function loadingLabel(el) {
        if (!el) return 'Loading';
        var label = el.getAttribute('aria-label') || el.getAttribute('data-loader') || '';
        if (!label && el.tagName === 'FORM') {
            var submitter = el.querySelector('button[type="submit"], input[type="submit"], button:not([type])');
            if (submitter) return loadingLabel(submitter);
        }
        if (!label && el.tagName !== 'FORM') label = el.innerText || el.value || '';
        label = String(label).replace(/\s+/g, ' ').trim();
        return label ? 'Loading ' + label : 'Loading';
    }

    /* ---------------- compact logo inside a busy button ---------------- */
    var MINI = '<svg viewBox="0 0 190 210" aria-hidden="true">' +
        '<path d="M136 62C134 36 114 24 92 24 66 24 52 42 52 64c0 20 16 32 34 40-20 8-36 22-36 44 0 24 18 38 44 38 22 0 40-12 44-36" fill="none" stroke="var(--btn-fg,#fff)" stroke-width="10" stroke-linecap="round"/>' +
        '<rect x="88" y="56" width="14" height="96" fill="var(--btn-fg,#fff)"/>' +
        '<path d="M98 102 148 62M98 106l54 48" fill="none" stroke="var(--btn-fg,#fff)" stroke-width="10" stroke-linecap="square"/></svg>';

    function mount(btn, st) {
        var cs = getComputedStyle(btn), size, w = btn.clientWidth, h = btn.clientHeight;
        st.pos = btn.style.position;
        if (cs.position === 'static') btn.style.position = 'relative';
        size = Math.max(12, Math.min(22, Math.round(h * 0.5)));
        btn.style.setProperty('--pc-s', size + 'px');
        btn.style.setProperty('--pc-run', Math.max(20, w - size - 12) + 'px');
        btn.style.setProperty('--pc-hop', Math.max(4, Math.min(14, h - size - 8)) + 'px');
        btn.style.setProperty('--pc-t', Math.max(.9, Math.min(2, w / 160)).toFixed(2) + 's');
        st.track = document.createElement('span');
        st.track.className = 'pc-track';
        st.track.setAttribute('aria-hidden', 'true');
        st.track.innerHTML = '<span class="pc-bx"><span class="pc-by"><span class="pc-bs" style="display:block">' + MINI + '</span></span></span>';
        btn.appendChild(st.track);
        btn.classList.add('pc-busy');
        btn.setAttribute('aria-busy', 'true');
    }
    function unmount(btn, st) {
        if (st.track && st.track.parentNode) st.track.parentNode.removeChild(st.track);
        btn.classList.remove('pc-busy');
        btn.removeAttribute('aria-busy');
        btn.style.position = st.pos || '';
        ['--pc-s', '--pc-run', '--pc-hop', '--pc-t'].forEach(function (p) { btn.style.removeProperty(p); });
        st.track = null;
    }
    // Returns a function that releases the busy state. Counted per button, so overlapping requests are safe.
    function start(btn) {
        if (btn.tagName === 'INPUT') return function () {};      // <input type=submit> cannot hold a mark; the overlay covers it
        var st = btn.__pc || (btn.__pc = { n: 0, t: 0 }), released = false;
        st.n++;
        if (st.n === 1) { st.t = Date.now(); mount(btn, st); }
        return function () {
            if (released) return; released = true;
            setTimeout(function () { if (--st.n === 0) unmount(btn, st); }, Math.max(0, config.minButton - (Date.now() - st.t)));
        };
    }
    function btnBusy(btn, promise) {
        var stop = start(btn);
        return Promise.resolve(promise).then(function (v) { stop(); return v; }, function (e) { stop(); throw e; });
    }

    // A busy button ignores further clicks and Enter presses, so nothing is posted twice
    var lastClick = { el: null, at: 0 };
    document.addEventListener('click', function (e) {
        var b = e.target.closest && e.target.closest('button, input[type=submit], input[type=button], [data-pc]');
        if (!b || b.hasAttribute('data-no-loader')) return;
        if (b.classList.contains('pc-busy')) { e.preventDefault(); e.stopImmediatePropagation(); return; }
        lastClick = { el: b, at: Date.now() };
    }, true);

    /* ---------------- automatic wiring around fetch ---------------- */
    function watch(opts) {
        if (window.__plWatch) return;
        window.__plWatch = true;
        opts = opts || {};
        var btnDelay = opts.buttonDelay == null ? 120 : opts.buttonDelay;
        var ovDelay = opts.overlayDelay == null ? 900 : opts.overlayDelay;
        var orig = window.fetch.bind(window);
        window.fetch = function (input, init) {
            var method = String((init && init.method) || (input && input.method) || 'GET').toUpperCase();
            var t1 = null, t2 = null, wd = null, stopBtn = null, overlayed = false, btn = null;
            if (method !== 'GET' && method !== 'HEAD') {      // polling and page loads (GET) never trigger a loader
                if (lastClick.el && Date.now() - lastClick.at < 1200 && document.contains(lastClick.el)) btn = lastClick.el;
                if (btn) {
                    t1 = setTimeout(function () { stopBtn = start(btn); }, btnDelay);
                } else if (ovDelay > 0) {
                    t2 = setTimeout(function () {
                        overlayed = true; show('Processing request');
                        wd = setTimeout(function () { overlayed = false; hide(true); }, config.overlayWatchdog);
                    }, ovDelay);
                }
            }
            function done() {
                clearTimeout(t1); clearTimeout(t2); clearTimeout(wd);
                if (stopBtn) stopBtn();
                if (overlayed) hide();
            }
            var p = orig(input, init);
            p.then(done, done);
            return p;
        };
    }

    /* Show progress for form submissions that change data, not for ordinary GET navigation/searches. */
    document.addEventListener('submit', function (e) {
        var f = e.target, method;
        if (e.defaultPrevented || !f || !f.matches || !f.matches('form') || f.hasAttribute('data-no-loader')) return;
        method = (f.method || 'get').toLowerCase();
        if ((f.target && f.target !== '_self') || method === 'dialog' || (method === 'get' && !f.hasAttribute('data-loader'))) return;
        show(f.getAttribute('data-loader') || loadingLabel(e.submitter || f));
    });

    function releaseAll() {
        Array.prototype.forEach.call(document.querySelectorAll('.pc-busy'), function (b) {
            if (b.__pc) { b.__pc.n = 0; unmount(b, b.__pc); }
        });
    }
    window.addEventListener('pageshow', function (e) {
        if (e.persisted) { releaseAll(); hide(true); }
    });

    /* Start by itself on every page that includes this file */
    function auto() { watch(); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', auto); else auto();

    return { show: show, hide: hide, wrap: wrap, markup: markup, btn: btnBusy, watch: watch, config: config };
})();
