(function () {
    /**
     * Skillifly Analytics Tracker, loaded by templates/seo/tracker.html.
     * Records visits, time on screen, opened videos, how much of an uploaded video was played, and
     * clicks on the owner's contact links. Shown to the owner on /dashboard/analytics/.
     */
    if (window.sfAnalyticsLoaded) return;   // a page that includes the script twice must not count twice
    const username = (window.SF_ANALYTICS || {}).username;
    if (!username) return;
    window.sfAnalyticsLoaded = true;
    const pageProject = (document.currentScript && document.currentScript.dataset.project) || '';

    // Private windows can refuse storage: the visit is then one page long.
    function storage(kind) {
        const memory = {};
        return {
            get(key) { try { return window[kind].getItem(key); } catch (e) { return memory[key] || null; } },
            set(key, value) { try { window[kind].setItem(key, value); } catch (e) { memory[key] = value; } }
        };
    }
    const tab = storage('sessionStorage'), browser = storage('localStorage');
    const newId = prefix => prefix + Math.random().toString(36).slice(2, 11) + '_' + Date.now();

    // Small previews of a portfolio inside another page are not visits, and neither are the owner's own.
    // The insights page marks the owner's browser; ?sf_me=1 does the same on a custom domain.
    const query = new URLSearchParams(location.search);
    if (query.get('embed') === '1') return;
    const OWNER = 'sf_owner:' + username;
    if (query.get('sf_me') === '1') browser.set(OWNER, '1');
    if (browser.get(OWNER)) return;

    let visitorId = browser.get('sf_visitor');
    if (!visitorId) browser.set('sf_visitor', visitorId = newId('v_'));

    // One visit = one tab, until it has been left alone for half an hour.
    const SID = 'sf_sid:' + username, SEEN = 'sf_seen:' + username;
    let sessionId = tab.get(SID);
    if (!sessionId || Date.now() - (parseInt(tab.get(SEEN), 10) || 0) > 30 * 60000) {
        sessionId = newId('sid_');
        tab.set(SID, sessionId);
    }

    // Time adds up over the pages of the visit, and only while the page is on screen.
    const TIME = 'sf_seconds:' + sessionId;
    let seconds = parseFloat(tab.get(TIME)) || 0;
    let since = document.hidden ? null : Date.now();
    function countTime() {
        const now = Date.now();
        if (since !== null) seconds += (now - since) / 1000;
        since = document.hidden ? null : now;
        tab.set(TIME, String(seconds));
        tab.set(SEEN, String(now));
    }

    // The same site serves custom domains, so the path alone is enough.
    const endpoint = '/api/track/';
    function bodyOf(eventType, details) {
        countTime();
        return JSON.stringify(Object.assign({
            username: username, session_id: sessionId, visitor_id: visitorId,
            event_type: eventType, duration: Math.floor(seconds)
        }, details || {}));
    }

    // The visit row must exist before anything is added to it, so events wait for the first request.
    let waiting = [];
    function track(eventType, details) {
        const body = bodyOf(eventType, details);
        if (waiting) waiting.push(body); else send(body);
    }
    function send(body) {
        if (navigator.sendBeacon) navigator.sendBeacon(endpoint, body);
        else fetch(endpoint, { method: 'POST', body: body, keepalive: true }).catch(() => {});
    }
    function release() {
        const queue = waiting || [];
        waiting = null;
        queue.forEach(send);
    }
    fetch(endpoint, {
        method: 'POST', keepalive: true, headers: { 'Content-Type': 'application/json' },
        body: bodyOf('view', {
            page: (location.pathname + location.search).slice(0, 500),
            referrer: document.referrer.slice(0, 500),
            project_id: pageProject
        })
    }).catch(() => {}).then(release);
    window.addEventListener('pagehide', release);

    // Heartbeat to track time spent (every 20 seconds)
    setInterval(() => { if (!document.hidden) track('heartbeat'); }, 20000);

    const opened = new Set([pageProject]);
    function open(projectId) {
        if (!projectId || opened.has(projectId)) return;
        opened.add(projectId);
        track('project_click', { project_id: projectId });
    }

    // Links are caught before the theme's own handlers. The server knows which ones are the owner's contacts.
    const contacts = new Set();
    document.addEventListener('click', e => {
        if (!e.target.closest) return;
        const card = e.target.closest('[data-project-id]');
        if (card) open(card.getAttribute('data-project-id'));
        const link = e.target.closest('a[href]');
        if (!link || contacts.has(link.href)) return;
        if (/^(mailto|tel|sms|whatsapp):/i.test(link.href) || (/^https?:$/.test(link.protocol) && link.host !== location.host)) {
            contacts.add(link.href);
            track('contact_click', { url: link.href.slice(0, 500) });
        }
    }, true);

    // Reels play as they are scrolled into view, so seeing one counts as opening it
    const reels = new IntersectionObserver(entries => {
        entries.forEach(entry => { if (entry.isIntersecting) open(entry.target.getAttribute('data-project-id')); });
    }, { threshold: 0.6 });
    document.querySelectorAll('.reel-slide[data-project-id]').forEach(el => reels.observe(el));

    // Uploaded videos (.sfp, see sf_player.js): the share that was really played, so skipping to the
    // end does not count as watching. Media events don't bubble, but they can be captured.
    const STEPS = [10, 25, 50, 75, 90, 100];
    const played = new Map();   // project id -> { pct, sent }
    function playedShare(video) {
        let total = 0;
        for (let i = 0; i < video.played.length; i++) total += video.played.end(i) - video.played.start(i);
        return Math.min(100, Math.round(total / video.duration * 100));
    }
    function watching(e) {
        const video = e.target;
        if (!video.duration || !isFinite(video.duration) || !video.closest || !video.closest('.sfp')) return;
        const card = video.closest('[data-project-id]');
        const projectId = card ? card.getAttribute('data-project-id') : pageProject;
        if (!projectId) return;
        const state = played.get(projectId) || { pct: 0, sent: 0 };
        played.set(projectId, state);
        state.pct = Math.max(state.pct, playedShare(video));
        const step = STEPS.filter(s => s <= state.pct).pop() || 0;
        if (step > state.sent) {
            state.sent = state.pct;
            track('video_watch', { project_id: projectId, pct: state.pct });
        }
    }
    ['timeupdate', 'ended'].forEach(type => document.addEventListener(type, watching, true));

    // Leaving, or switching to another tab or app
    document.addEventListener('visibilitychange', () => {
        if (!document.hidden) return countTime();
        played.forEach((state, projectId) => {
            if (state.pct > state.sent) {
                state.sent = state.pct;
                track('video_watch', { project_id: projectId, pct: state.pct });
            }
        });
        track('exit');
    });
})();
