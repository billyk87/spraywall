/* Boot the real page in jsdom and drive it, because there is no browser on
   this box. Asserts the plumbing a user would notice: the svg gets in, the
   geometry is adopted from its viewBox, holds select, the count tracks, and
   the number labels are built on demand.

   node scripts/page_check.js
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

async function main() {
    const html = read('index.html');
    const dom = new JSDOM(html, {
        url: 'http://localhost:8100/',
        runScripts: 'dangerously',
        pretendToBeVisual: true,
        beforeParse(window) {
            window.fetch = (url, opts) => {
                const u = String(url);
                if (u.indexOf('/api/review') === 0) {
                    const body = JSON.parse((opts && opts.body) || '{}');
                    return Promise.resolve({ ok: true, status: 200,
                        json: () => Promise.resolve({ ok: true, id: body.id || 1,
                            hold: { d: 'M 0 0 L 1 0 L 1 1 Z', review: { verdict: body.verdict } },
                            group: '' }) });
                }
                if (u.indexOf('/api/request') === 0) {
                    return Promise.resolve({ ok: true, status: 200,
                        json: () => Promise.resolve({ ok: true, queued: true, ts: 1, id: 1 }) });
                }
                if (u.indexOf('/api/requests') === 0) {
                    return Promise.resolve({ ok: true, status: 200,
                        json: () => Promise.resolve({ requests: [] }) });
                }
                if (u.indexOf('/api/version') === 0) {
                    return Promise.resolve({ ok: true, status: 200,
                        json: () => Promise.resolve({ version: 'v1' }) });
                }
                const name = u.replace(/^https?:\/\/[^/]+\//, '')
                    .replace(/^\/+/, '').split('?')[0];
                try {
                    const body = read(name);
                    return Promise.resolve({
                        ok: true,
                        status: 200,
                        text: () => Promise.resolve(body),
                        json: () => Promise.resolve(JSON.parse(body))
                    });
                } catch (err) {
                    return Promise.resolve({ ok: false, status: 404, text: () => Promise.resolve('') });
                }
            };
            window.navigator.clipboard = { writeText: () => Promise.resolve() };
        }
    });

    const { window } = dom;
    // jsdom's css parser blows the stack on `transform`, and it does that
    // through a proxy that shadowing the prototype cannot reach. only the
    // logic is under test here — the transform maths is covered by
    // test/viewmath.test.js — so give these elements a plain style bag.
    ['photo-viewport', 'svg-viewport', 'photo-content', 'svg-content'].forEach((id) => {
        const el = window.document.getElementById(id);
        Object.defineProperty(el, 'style', { value: {}, configurable: true });
    });

    // jsdom has no canvas; the review modal only needs a context that accepts
    // drawing calls and returns a buffer
    window.HTMLCanvasElement.prototype.getContext = function () {
        return {
            drawImage: function () {},
            getImageData: function (x, y, w, h) {
                return { data: new Uint8ClampedArray(Math.max(4, w * h * 4)) };
            },
            fillRect: function () {},
            clearRect: function () {}
        };
    };

    // scripts referenced with src are not fetched here, so run them by hand
    window.eval(read('viewmath.js'));
    window.eval(read('review.js'));
    window.eval(read('app.js'));

    // review.js decodes its modal photo from an Image; record what it asks
    // for so the reference-picker behaviour is testable without a browser
    const loadedImages = [];
    const RealImage = window.Image;
    window.Image = function () {
        const img = new RealImage();
        Object.defineProperty(img, 'src', {
            get: function () { return img.__src || ''; },
            set: function (v) { img.__src = String(v); loadedImages.push(String(v)); }
        });
        return img;
    };

    const waitFor = async (fn, ms = 2000) => {
        const t0 = Date.now();
        while (Date.now() - t0 < ms) {
            if (fn()) return true;
            await new Promise((r) => setTimeout(r, 20));
        }
        return false;
    };

    const doc = window.document;
    const injected = await waitFor(() => doc.querySelectorAll('#svg-content svg [data-hold-id]').length > 0);
    check('the wall svg is injected into the page', injected);
    const appReady = await waitFor(() => window.__sprayReady === true);
    check('the page finishes wiring itself up', appReady);

    const outlineSel = doc.getElementById('outline-src');
    check('the Lasso wall is the default outline',
        outlineSel.value === 'walls/wall_lasso.svg', outlineSel.value);
    check('the old build is still selectable in the outline picker',
        !!outlineSel.querySelector('option[value="wall.svg"]'));
    check('the default option is labelled as the SAM 2 build',
        /SAM 2/i.test((outlineSel.selectedOptions[0] || {}).textContent || ''),
        (outlineSel.selectedOptions[0] || {}).textContent);
    check('the previous Lasso build is still selectable',
        !!outlineSel.querySelector('option[value="walls/wall_lasso_v4.svg"]'));
    check('the muted-colour SAM 2 build is selectable',
        !!outlineSel.querySelector('option[value="walls/wall_sam_muted.svg"]'));

    const groups = doc.querySelectorAll('#wall-svg [data-hold-id]');
    check('every hold is a group', groups.length, groups.length + ' holds');
    check('the hold count is shown in the header',
        /^\d+ holds$/.test(doc.getElementById('hold-count').textContent),
        doc.getElementById('hold-count').textContent);

    const svg = doc.getElementById('wall-svg');
    const vb = svg.getAttribute('viewBox').split(/\s+/).map(Number);
    const content = doc.getElementById('svg-content');
    check('the pane adopts the wall projection',
        content.style.width === vb[2] + 'px' && content.style.height === vb[3] + 'px',
        content.style.width + ' x ' + content.style.height + ' vs viewBox ' + vb.join(' '));
    // a flat projection: axis aligned and at the wall's real proportions
    const aspect = vb[2] / vb[3];
    check('the projection is the flattened wall, not the photo',
        Math.abs(aspect - 0.792) < 0.02, 'aspect ' + aspect.toFixed(3));

    // click a hold: it selects, the footer reads the id and colour, the count moves
    const first = groups[0];
    const id = first.dataset.holdId;
    first.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    check('clicking a hold selects it', first.classList.contains('is-selected'));
    check('the footer names the hold',
        doc.getElementById('readout').textContent.indexOf('hold ' + id) === 0,
        doc.getElementById('readout').textContent);
    check('the count follows the selection',
        doc.getElementById('count').textContent === '1 hold',
        doc.getElementById('count').textContent);

    // shift-click a second one, then escape clears
    groups[1].dispatchEvent(new window.MouseEvent('click', { bubbles: true, shiftKey: true }));
    check('shift-click adds a second hold',
        doc.getElementById('count').textContent === '2 holds',
        doc.getElementById('count').textContent);
    doc.dispatchEvent(new window.KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    check('escape clears the selection', doc.getElementById('count').textContent === '0 holds');

    // numbers are built from holds.json on demand
    const labelsBox = doc.getElementById('labels');
    labelsBox.checked = true;
    labelsBox.dispatchEvent(new window.Event('change', { bubbles: true }));
    const built = await waitFor(() => doc.querySelectorAll('#wall-svg .hold-label').length > 0);
    check('the numbers toggle builds a label per hold', built,
        doc.querySelectorAll('#wall-svg .hold-label').length + ' labels');
    check('numbers are hidden until asked for',
        stylesHidden(doc.getElementById('wall-svg'), '.hold-labels'));

    // the reference pane defaults to the clean rectified projection (the real
    // photograph), not the flat-colour pass and not the unrectified photo
    check('reference defaults to the clean rectified image',
        doc.getElementById('ref-img').getAttribute('src') === 'rectified_clean.jpg');


    // the editing tools act on the old cartoon build, so select it first
    outlineSel.value = 'wall.svg';
    outlineSel.dispatchEvent(new window.Event('change', { bubbles: true }));
    const oldLoaded = await waitFor(() =>
        (doc.getElementById('subtitle').textContent || '').indexOf('old build') >= 0);
    check('switching to the old build loads it', oldLoaded,
        doc.getElementById('subtitle').textContent);

    // drawing mode: no canvas needed for this part, it is pure event plumbing
    const fixBtn = doc.getElementById('fix-mode');
    check('the editing tools come back on the old build', fixBtn.disabled === false);
    fixBtn.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    check('fix mode turns on', fixBtn.textContent === 'Stop fixing', fixBtn.textContent);

    const pane = doc.getElementById('svg-viewport');
    const ev = (type, x, y) => new window.MouseEvent(type, { bubbles: true, clientX: x, clientY: y, button: 0 });
    pane.dispatchEvent(ev('pointerdown', 100, 100));
    for (let i = 1; i <= 8; i++) pane.dispatchEvent(ev('pointermove', 100 + i * 12, 100 + i * 9));
    pane.dispatchEvent(ev('pointerup', 196, 172));

    const preview = doc.querySelector('#wall-svg .draw-preview');
    check('the drawn outline is shown', !!preview && (preview.getAttribute('d') || '').indexOf('M ') === 0);
    check('the outline closes on itself',
        !!preview && /Z\s*$/.test(preview.getAttribute('d') || ''));
    check('rebuild becomes available after a stroke',
        doc.getElementById('rebuild').disabled === false);
    check('a stroke selects nothing as a problem',
        doc.getElementById('count').textContent === '0 holds',
        doc.getElementById('count').textContent);


    // asking the agent: pick a hold, open the panel, send
    const subject = doc.querySelectorAll('#wall-svg [data-hold-id]')[2];
    subject.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    doc.getElementById('ask-agent').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    check('the agent panel opens for a hold', doc.getElementById('agent-panel').hidden === false);
    doc.getElementById('agent-input').value = 'the bolt is in the wrong place';
    doc.getElementById('agent-form').dispatchEvent(new window.Event('submit', { bubbles: true, cancelable: true }));
    const queuedLine = await waitFor(() =>
        /queued hold #\d+/.test(doc.getElementById('agent-log').textContent || ''));
    check('a message is queued to the server', queuedLine,
        doc.getElementById('agent-log').textContent);


    // review mode: the modal lists a hold and a verdict advances it
    const startApproved = JSON.parse(read('holds.json')).holds
        .filter((h) => h.locked).length;
    doc.getElementById('review-holds').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const reviewed = await waitFor(() =>
        /Hold \d+ ·/.test((doc.querySelector('.review-head') || {}).textContent || ''));
    check('the review modal shows a hold', reviewed,
        (doc.querySelector('.review-head') || {}).textContent);
    const cleanRef = await waitFor(() =>
        loadedImages.indexOf('rectified_clean.jpg') >= 0);
    check('the review modal loads the selected clean reference photo',
        cleanRef, loadedImages.join(', ') || 'no image requested');
    check('a photo pane and a vector pane are drawn',
        doc.querySelectorAll('.review-photo').length === 1 &&
        doc.querySelectorAll('.review-svg').length === 1);
    const goodBtn = Array.from(doc.querySelectorAll('.review-foot button'))
        .find((b) => /Good/i.test(b.textContent));
    goodBtn.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const advanced = await waitFor(() => {
        const t = (doc.querySelector('.review-head') || {}).textContent || '';
        return new RegExp((startApproved + 1) + ' approved').test(t);
    }, 3000);
    check('marking a hold good records it and moves on', advanced,
        (doc.querySelector('.review-head') || {}).textContent);


    // the close button must actually close: display:flex beats [hidden]
    // unless the stylesheet forces it, which is what broke before
    const css = read('style.css');
    check('the stylesheet lets [hidden] win', /\[hidden\] \{ display: none !important; \}/.test(css));
    doc.querySelector('.review-close').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    check('the close button closes the review', doc.querySelector('.review-modal').hidden === true);

    // changing the reference picker must change what the next review loads
    const refSel = doc.getElementById('ref-source');
    refSel.value = 'rectified.jpg';
    refSel.dispatchEvent(new window.Event('change', { bubbles: true }));
    loadedImages.length = 0;

    // draw mode: zoom controls exist, and releasing anywhere ends the stroke
    doc.getElementById('review-holds').dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    const refFollowed = await waitFor(() =>
        loadedImages.indexOf('rectified.jpg') >= 0);
    check('the review modal follows the reference picker', refFollowed,
        loadedImages.join(', ') || 'no image requested');
    const drawBtn = Array.from(doc.querySelectorAll('.review-foot button'))
        .find((b) => /Draw the outline/i.test(b.textContent));
    drawBtn.dispatchEvent(new window.MouseEvent('click', { bubbles: true }));
    await waitFor(() => doc.querySelector('.review-tools'));
    check('draw mode offers zoom and reset', !!doc.querySelector('.review-tools') &&
        Array.from(doc.querySelectorAll('.review-tools button')).some((b) => b.textContent === '+'),
        (doc.querySelector('.review-tools') || {}).textContent);
    const wrap = doc.querySelector('.review-draw');
    const dw = (t, x, y) => new window.MouseEvent(t, { bubbles: true, clientX: x, clientY: y, button: 0, buttons: 1 });
    wrap.dispatchEvent(dw('pointerdown', 60, 60));
    for (let i = 1; i <= 6; i++) wrap.dispatchEvent(dw('pointermove', 60 + i * 14, 60 + i * 11));
    doc.dispatchEvent(new window.MouseEvent('pointerup', { bubbles: true, button: 0, buttons: 0 }));
    const line = doc.querySelector('.review-sketch path');
    check('the traced line closes when the button is released',
        !!line && /Z\s*$/.test(line.getAttribute('d') || ''),
        line ? String(line.getAttribute('d')).slice(-18) : 'no path');
    check('the note field is available for this hold', !!doc.querySelector('.review-note'));

    console.log(failures === 0 ? '\nall page checks passed' : '\n' + failures + ' check(s) failed');
    process.exit(failures === 0 ? 0 : 1);
}

function stylesHidden() {
    // jsdom does not apply the stylesheet, so assert the rule exists instead
    const css = read('style.css');
    return /#wall-svg \.hold-labels \{ display: none; \}/.test(css);
}

main().catch((e) => { console.error(e); process.exit(1); });
