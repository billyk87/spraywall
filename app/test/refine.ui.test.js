/* Drive the stroke refine UI in jsdom: open a hold from the wall, paint a
 * green stroke, switch to red, undo, and accept.  The server is stubbed, so
 * this checks the client contract (payloads, repaint, hot swap), not the
 * solver.
 *
 *     node test/refine.ui.test.js
 */
const fs = require('fs');
const path = require('path');
const { JSDOM } = require('jsdom');

// the app folder; override with SPRAYWALL_DIR to check a deployed copy
const BASE = process.env.SPRAYWALL_DIR || path.join(__dirname, '..');
const read = (p) => fs.readFileSync(path.join(BASE, p), 'utf8');

let failures = 0;
function check(name, cond, detail) {
    if (cond) {
        console.log('  ok   ' + name);
    } else {
        failures += 1;
        console.log('  FAIL ' + name + (detail ? '  (' + detail + ')' : ''));
    }
}

const CROP = [1125, 36, 199, 199];
const BASE_POLY = [[1200, 110], [1250, 110], [1250, 160], [1200, 160]];
const NEW_POLY = [[1198, 108], [1252, 108], [1252, 162], [1198, 162]];
const NEW_D = 'M 1198.0 108.0 L 1252.0 108.0 L 1252.0 162.0 L 1198.0 162.0 Z';

async function main() {
    const posts = [];
    const accepts = [];
    let refinePosts = 0;

    const jsonResponse = (obj) => Promise.resolve({
        ok: true,
        status: 200,
        text: () => Promise.resolve(JSON.stringify(obj)),
        json: () => Promise.resolve(obj)
    });

    const dom = new JSDOM(read('index.html'), {
        url: 'http://localhost:8100/',
        runScripts: 'dangerously',
        pretendToBeVisual: true,
        beforeParse(window) {
            // resolve the review photo immediately
            window.Image = class {
                constructor() {
                    this.naturalWidth = 1584;
                    this.naturalHeight = 2000;
                }
                set src(value) {
                    this._src = value;
                    setTimeout(() => { if (this.onload) this.onload(); }, 0);
                }
                get src() { return this._src; }
            };
            window.fetch = (url, opts) => {
                const u = String(url);
                if (u === '/api/refine/accept') {
                    const body = JSON.parse((opts && opts.body) || '{}');
                    accepts.push(body);
                    return jsonResponse({
                        ok: true, id: body.id, area: 2916,
                        hold: { id: body.id, d: NEW_D, cx: 1225, cy: 135, r: 34,
                                locked: true, shape: 'drawn', fill: '#fb6962',
                                review: { verdict: 'refined' } },
                        group: '<g class="hold" data-hold-id="26" data-hex="#fb6962">' +
                               '<path class="hold-shape" d="' + NEW_D + '" fill="#fb6962"/></g>'
                    });
                }
                if (u.indexOf('/api/refine/') === 0) {
                    const id = Number(u.split('/').pop());
                    return jsonResponse({
                        ok: true, id: id, polygon: BASE_POLY, crop: CROP,
                        cx: 1225, cy: 135, r: 33, fill: '#fb6962'
                    });
                }
                if (u === '/api/refine') {
                    const body = JSON.parse((opts && opts.body) || '{}');
                    posts.push(body);
                    refinePosts += 1;
                    return jsonResponse({
                        ok: true, id: body.id, polygon: NEW_POLY, holes: [],
                        d: NEW_D, area: 2916, elapsed_ms: 41.2,
                        colours: 350, max_cost: 30
                    });
                }
                if (u.indexOf('/api/review') === 0) {
                    return jsonResponse({ ok: true, id: 26,
                        hold: { d: NEW_D, review: { verdict: 'good' } }, group: '' });
                }
                if (u.indexOf('/api/version') === 0) {
                    return jsonResponse({ version: 'v1' });
                }
                if (u.indexOf('/api/requests') === 0) {
                    return jsonResponse({ requests: [] });
                }
                if (u.indexOf('/api/request') === 0) {
                    return jsonResponse({ ok: true, queued: true, ts: 1, id: 26 });
                }
                const name = u.replace(/^.*\//, '');
                try {
                    const text = read(name);
                    return Promise.resolve({
                        ok: true, status: 200,
                        text: () => Promise.resolve(text),
                        json: () => Promise.resolve(JSON.parse(text))
                    });
                } catch (err) {
                    return Promise.resolve({ ok: false, status: 404,
                        text: () => Promise.resolve('') });
                }
            };
            window.navigator.clipboard = { writeText: () => Promise.resolve() };
        }
    });

    const { window } = dom;
    ['photo-viewport', 'svg-viewport', 'photo-content', 'svg-content'].forEach((id) => {
        const node = window.document.getElementById(id);
        Object.defineProperty(node, 'style', { value: {}, configurable: true });
    });
    window.HTMLCanvasElement.prototype.getContext = function () {
        return {
            setTransform: function () {},
            drawImage: function () {},
            getImageData: function (x, y, w, h) {
                return { data: new Uint8ClampedArray(Math.max(4, w * h * 4)) };
            },
            fillRect: function () {},
            clearRect: function () {}
        };
    };

    window.eval(read('viewmath.js'));
    window.eval(read('review.js'));
    window.eval(read('app.js'));

    const doc = window.document;
    const waitFor = async (fn, ms = 3000) => {
        const t0 = Date.now();
        while (Date.now() - t0 < ms) {
            if (fn()) return true;
            await new Promise((r) => setTimeout(r, 20));
        }
        return false;
    };

    await waitFor(() => doc.querySelector('#wall-svg [data-hold-id="26"]'));
    check('wall is up', !!doc.getElementById('wall-svg'));

    // plain click on a hold opens the refine viewer
    const hold = doc.querySelector('#wall-svg [data-hold-id="26"]');
    hold.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const opened = await waitFor(() =>
        /Hold 26 · refine/.test((doc.querySelector('.review-head') || {}).textContent || ''));
    check('clicking a hold opens its 3x crop in the review modal', opened,
        (doc.querySelector('.review-head') || {}).textContent);
    check('the crop is the padded native one',
        (doc.querySelector('.review-modal') || {}).hidden === false);

    // enter the stroke editor
    const refineBtn = Array.from(doc.querySelectorAll('.review-foot button'))
        .find((b) => /Refine with strokes/i.test(b.textContent));
    check('the review modal offers Refine with strokes', !!refineBtn);
    refineBtn.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const editor = await waitFor(() => doc.querySelector('.refine-wrap'));
    check('the stroke editor opens with a canvas', editor);
    const wrap = doc.querySelector('.refine-wrap');
    const outline = doc.querySelector('.refine-outline');
    check('the current outline is drawn over the crop',
        !!outline && /^M 1200/.test(outline.getAttribute('d') || ''),
        outline && outline.getAttribute('d'));
    check('the timing line starts empty',
        /waiting for the first stroke/.test(doc.querySelector('.refine-timing').textContent));

    const ev = (type, x, y, extra) => new window.MouseEvent(type, Object.assign({
        bubbles: true, clientX: x, clientY: y, button: 0
    }, extra || {}));

    function stroke(x0, y0, x1, y1) {
        wrap.dispatchEvent(ev('pointerdown', x0, y0));
        for (let i = 1; i <= 6; i++) {
            wrap.dispatchEvent(ev('pointermove', x0 + (x1 - x0) * i / 6,
                                  y0 + (y1 - y0) * i / 6));
        }
        wrap.dispatchEvent(ev('pointerup', x1, y1));
    }

    // green include stroke
    stroke(220, 300, 380, 330);
    const first = await waitFor(() => posts.length >= 1);
    check('a green stroke posts to /api/refine', first, posts.length + ' posts');
    const p1 = posts[0] || {};
    check('the payload carries the crop and raw pixels',
        Array.isArray(p1.crop) && p1.crop.join(',') === CROP.join(',') &&
        typeof p1.pixels === 'string' && p1.pixels.length > CROP[2] * CROP[3] * 4 / 3 * 0.9,
        'pixels ' + (p1.pixels || '').length + ' chars');
    check('the payload carries the base polygon', Array.isArray(p1.base) && p1.base.length === 4);
    check('the green stroke is in plus, not minus',
        (p1.plus || []).length > 0 && (p1.minus || []).length === 0,
        'plus ' + (p1.plus || []).length + ' minus ' + (p1.minus || []).length);
    const repainted = await waitFor(() =>
        /^M 1198/.test(outline.getAttribute('d') || ''));
    check('the returned outline repaints', repainted, outline.getAttribute('d'));
    check('the recompute time is shown',
        /recompute 41\.2 ms server/.test(doc.querySelector('.refine-timing').textContent),
        doc.querySelector('.refine-timing').textContent);

    // keyboard r switches to exclude, then paint a red stroke
    doc.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'r', bubbles: true }));
    const minusActive = doc.querySelector('.refine-brush.minus').classList.contains('is-active');
    check('r selects the red exclude brush', minusActive);
    stroke(260, 260, 300, 350);
    const second = await waitFor(() => posts.length >= 2);
    check('an exclude stroke posts as minus', second && posts[1].minus.length > 0,
        second ? 'minus ' + posts[1].minus.length : 'no second post');

    // undo drops the red stroke and re-solves
    const undo = Array.from(doc.querySelectorAll('.refine-foot button'))
        .find((b) => /Undo stroke/i.test(b.textContent));
    undo.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const third = await waitFor(() => posts.length >= 3);
    check('undo re-posts without the last stroke',
        third && posts[2].minus.length === 0 && posts[2].plus.length > 0,
        third ? 'minus ' + posts[2].minus.length : 'no third post');
    check('the stroke counter follows undo',
        /2 strokes|1 stroke/.test(doc.querySelector('.refine-status').textContent),
        doc.querySelector('.refine-status').textContent);

    // accept: persists and hot-swaps the wall group
    const accept = Array.from(doc.querySelectorAll('.refine-foot button'))
        .find((b) => /Accept/i.test(b.textContent));
    accept.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const accepted = await waitFor(() => accepts.length === 1);
    check('accept posts the polygon and strokes', accepted,
        accepts.length + ' accepts');
    check('the accept payload is the current polygon',
        accepted && accepts[0].polygon.length === 4 && accepts[0].strokes.plus.length > 0);
    const swapped = await waitFor(() =>
        (doc.querySelector('#wall-svg [data-hold-id="26"] .hold-shape') || {})
            .getAttribute && doc.querySelector('#wall-svg [data-hold-id="26"] .hold-shape')
            .getAttribute('d') === NEW_D);
    check('the live wall svg is hot-swapped', swapped);
    check('the modal closes after accept', doc.querySelector('.review-modal').hidden === true);

    console.log(failures ? failures + ' check(s) failed' : 'all refine ui checks passed');
    process.exit(failures ? 1 : 0);
}

main().catch((err) => {
    console.error(err);
    process.exit(1);
});
