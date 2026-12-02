/* spray wall dev — pan, zoom and select. no build step, same idea as the
   map page: one transform on a 1773x2364 content box so the photo and the
   svg share geometry exactly and stay in step. */
(function () {
    'use strict';

    var VM = window.ViewMath;

    function createViewport(viewport, content, opts) {
        opts = opts || {};
        var state = { scale: 1, x: 0, y: 0 };
        var pointers = new Map();
        var pinch = null;
        var moved = 0;
        var downAt = 0;
        var changed = opts.onChange || function () {};

        viewport.style.touchAction = 'none';
        content.style.transformOrigin = '0 0';

        function measure() {
            return {
                vw: viewport.clientWidth || 1,
                vh: viewport.clientHeight || 1,
                cw: content.offsetWidth || 1,
                ch: content.offsetHeight || 1
            };
        }

        function minScale() { return VM.minScaleFor(measure()); }

        function clampPan() { VM.clampPan(state, measure()); }

        function apply() {
            content.style.transform =
                'translate(' + state.x + 'px,' + state.y + 'px) scale(' + state.scale + ')';
            changed(state);
        }

        function fit() {
            VM.fit(measure(), state);
            apply();
        }

        function zoomAt(cx, cy, factor) {
            VM.zoomAt(state, measure(), cx, cy, factor);
            apply();
        }

        viewport.addEventListener('wheel', function (e) {
            e.preventDefault();
            var r = viewport.getBoundingClientRect();
            zoomAt(e.clientX - r.left, e.clientY - r.top, e.deltaY < 0 ? 1.16 : 1 / 1.16);
        }, { passive: false });

        viewport.addEventListener('pointerdown', function (e) {
            if (opts.canPan && !opts.canPan()) return;
            if (viewport.setPointerCapture) {
                try { viewport.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
            }
            pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
            moved = 0;
            downAt = performance.now();
            if (pointers.size === 2) {
                var p = [...pointers.values()];
                pinch = {
                    dist: Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y),
                    scale: state.scale
                };
            }
        });

        viewport.addEventListener('pointermove', function (e) {
            if (!pointers.has(e.pointerId)) return;
            var prev = pointers.get(e.pointerId);
            var dx = e.clientX - prev.x, dy = e.clientY - prev.y;
            pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
            moved += Math.abs(dx) + Math.abs(dy);

            if (pinch && pointers.size === 2) {
                var p = [...pointers.values()];
                var dist = Math.hypot(p[0].x - p[1].x, p[0].y - p[1].y);
                if (pinch.dist > 0) {
                    var r = viewport.getBoundingClientRect();
                    var mx = (p[0].x + p[1].x) / 2 - r.left;
                    var my = (p[0].y + p[1].y) / 2 - r.top;
                    var target = pinch.scale * (dist / pinch.dist);
                    zoomAt(mx, my, target / state.scale);
                }
                return;
            }
            if (pointers.size === 1) {
                state.x += dx;
                state.y += dy;
                clampPan();
                apply();
            }
        });

        function release(e) {
            pointers.delete(e.pointerId);
            if (pointers.size < 2) pinch = null;
        }
        viewport.addEventListener('pointerup', release);
        viewport.addEventListener('pointercancel', release);

        // a real tap, not a drag: the pan layer must never eat a hold click
        viewport.addEventListener('click', function (e) {
            if (moved > 8 || performance.now() - downAt > 700) return;
            if (opts.onTap) opts.onTap(e);
        });

        viewport.addEventListener('dblclick', function (e) {
            var r = viewport.getBoundingClientRect();
            zoomAt(e.clientX - r.left, e.clientY - r.top, 2);
        });

        window.addEventListener('resize', function () { clampPan(); apply(); });

        return {
            state: state,
            fit: fit,
            apply: apply,
            set: function (s, x, y) { state.scale = s; state.x = x; state.y = y; apply(); },
            zoomBy: function (f) {
                var m = measure();
                zoomAt(m.vw / 2, m.vh / 2, f);
            }
        };
    }

    var HOLD_SELECTOR = '[data-hold-id]';
    var selected = new Set();
    var readout, countEl;

    function setStatus() {
        countEl.textContent = selected.size + (selected.size === 1 ? ' hold' : ' holds');
        var ask = document.getElementById('ask-agent');
        if (ask) ask.disabled = selected.size === 0;
        var btn = document.getElementById('copy-ids');
        btn.disabled = selected.size === 0;
        btn.textContent = 'Copy problem ids';
        var svg = document.getElementById('wall-svg');
        if (!svg) return;
        svg.querySelectorAll(HOLD_SELECTOR).forEach(function (el) {
            el.classList.toggle('is-selected', selected.has(el.dataset.holdId));
        });
    }

    // the page's own contrast rule: pick the readable ink for a hold colour
    function labelInk(hex) {
        if (!hex || hex.length < 7) return '#0b1017';
        var r = parseInt(hex.slice(1, 3), 16) / 255;
        var g = parseInt(hex.slice(3, 5), 16) / 255;
        var b = parseInt(hex.slice(5, 7), 16) / 255;
        var lum = 0.2126 * r + 0.7152 * g + 0.0722 * b;
        return lum > 0.45 ? '#0b1017' : '#e9eff5';
    }


    /* ---------- rebuilding a hold from a hand-drawn outline ---------- */

    // the photo is decoded once into a canvas so a crop can be read cheaply
    var photoCanvas = null;

    function loadPhoto() {
        if (photoCanvas) return Promise.resolve(photoCanvas);
        return new Promise(function (resolve, reject) {
            var img = new Image();
            img.onload = function () {
                var c = document.createElement('canvas');
                c.width = img.naturalWidth;
                c.height = img.naturalHeight;
                c.getContext('2d').drawImage(img, 0, 0);
                photoCanvas = c;
                resolve(c);
            };
            img.onerror = function () { reject(new Error('photo failed to load')); };
            img.src = 'rectified.jpg';
        });
    }

    function grabCrop(x0, y0, w, h) {
        var c = document.createElement('canvas');
        c.width = w; c.height = h;
        var ctx = c.getContext('2d', { willReadFrequently: true });
        ctx.drawImage(photoCanvas, x0, y0, w, h, 0, 0, w, h);
        var d = ctx.getImageData(0, 0, w, h).data;
        var rgb = new Uint8Array(w * h * 3);
        for (var i = 0, j = 0; i < d.length; i += 4) {
            rgb[j++] = d[i]; rgb[j++] = d[i + 1]; rgb[j++] = d[i + 2];
        }
        return rgb;
    }

    function toBase64(bytes) {
        var s = '', chunk = 0x8000;
        for (var i = 0; i < bytes.length; i += chunk) {
            s += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
        }
        return btoa(s);
    }

    // bounding box of the drawn points, padded, clamped to the photo
    function bboxOf(points, pad, w, h) {
        var xs = points.map(function (p) { return p[0]; });
        var ys = points.map(function (p) { return p[1]; });
        var x0 = Math.max(0, Math.floor(Math.min.apply(null, xs) - pad));
        var y0 = Math.max(0, Math.floor(Math.min.apply(null, ys) - pad));
        var x1 = Math.min(w, Math.ceil(Math.max.apply(null, xs) + pad));
        var y1 = Math.min(h, Math.ceil(Math.max.apply(null, ys) + pad));
        return [x0, y0, Math.max(1, x1 - x0), Math.max(1, y1 - y0)];
    }

    function polygonOfPath(d) {
        var nums = String(d).match(/-?\d+(?:\.\d+)?/g) || [];
        var pts = [];
        for (var i = 0; i + 1 < nums.length; i += 2) {
            pts.push([parseFloat(nums[i]), parseFloat(nums[i + 1])]);
        }
        return pts;
    }

    function init() {
        var leftPane = document.getElementById('photo-viewport');
        var rightPane = document.getElementById('svg-viewport');
        var leftContent = document.getElementById('photo-content');
        var rightContent = document.getElementById('svg-content');
        readout = document.getElementById('readout');
        countEl = document.getElementById('count');
        var syncBox = document.getElementById('sync');

        // mirroring one pane onto the other fires that pane's own onChange,
        // which fires this one again -- the guard stops the recursion
        var applying = false;
        function mirror(from, to) {
            if (!syncBox.checked || applying) return;
            applying = true;
            to.set(from.state.scale, from.state.x, from.state.y);
            applying = false;
        }
        function panAllowed() { return !fixMode; }
        var left = createViewport(leftPane, leftContent, {
            canPan: panAllowed,
            onChange: function () { mirror(left, right); }
        });
        var right = createViewport(rightPane, rightContent, {
            canPan: panAllowed,
            onChange: function () { mirror(right, left); }
        });

        // the wall's projection is whatever the svg declares; both panes are
        // sized from it so the photo and the vectors share one geometry
        function adoptGeometry() {
            var svg = document.getElementById('wall-svg');
            if (!svg) return;
            var vb = (svg.getAttribute('viewBox') || '').trim().split(/[\s,]+/).map(Number);
            if (vb.length !== 4 || !vb[2] || !vb[3]) return;
            [leftContent, rightContent].forEach(function (el) {
                el.style.width = vb[2] + 'px';
                el.style.height = vb[3] + 'px';
            });
        }

        // the fetch can win the race against DOMContentLoaded, especially on a
        // warm cache, so adopt now if the wall is already in.
        if (document.getElementById('wall-svg')) adoptGeometry();

        window.addEventListener('spray-ready', function () {
            adoptGeometry();
            left.fit();
            if (syncBox.checked) right.set(left.state.scale, left.state.x, left.state.y);
            document.getElementById('hold-count').textContent =
                (document.querySelectorAll('#wall-svg [data-hold-id]').length) + ' holds';
        });

        left.fit();
        window.__fit = function () { left.fit(); if (syncBox.checked) right.set(left.state.scale, left.state.x, left.state.y); };
        window.__fit();

        document.getElementById('zoom-in').addEventListener('click', function () { left.zoomBy(1.3); });
        document.getElementById('zoom-out').addEventListener('click', function () { left.zoomBy(1 / 1.3); });
        document.getElementById('fit').addEventListener('click', function () { window.__fit(); });
        document.getElementById('clear').addEventListener('click', function () {
            selected.clear(); setStatus();
        });
        document.getElementById('copy-ids').addEventListener('click', function () {
            var ids = [...selected].sort(function (a, b) { return a - b; });
            var text = JSON.stringify(ids);
            navigator.clipboard && navigator.clipboard.writeText(text);
            var b = document.getElementById('copy-ids');
            b.textContent = ids.length + ' ids copied';
            setTimeout(function () { b.textContent = 'Copy problem ids'; }, 1600);
        });

        var refImg = document.getElementById('ref-img');
        var refSelect = document.getElementById('ref-source');
        refImg.addEventListener('error', function () {
            if (refImg.getAttribute('src') !== 'original.jpg') {
                refSelect.value = 'original.jpg';
                refImg.src = 'original.jpg';
                refImg.style.objectFit = 'contain';
            }
        });
        refSelect.addEventListener('change', function () {
            refImg.style.objectFit = refSelect.value === 'original.jpg' ? 'contain' : 'fill';
            refImg.src = refSelect.value;
        });

        // numbers are built from holds.json rather than shipped in the svg,
        // so the vector file stays lean and the ids always match the data
        var labelsBox = document.getElementById('labels');
        var labelsBuilt = false;
        function buildLabels() {
            if (labelsBuilt) return;
            var svg = document.getElementById('wall-svg');
            if (!svg) return;
            fetch('holds.json').then(function (r) { return r.json(); }).then(function (data) {
                var g = document.createElementNS('http://www.w3.org/2000/svg', 'g');
                g.setAttribute('class', 'hold-labels');
                data.holds.forEach(function (h) {
                    var t = document.createElementNS('http://www.w3.org/2000/svg', 'text');
                    t.setAttribute('class', 'hold-label');
                    // the extraction places the label clear of the bolt holes;
                    // the centroid is only a fallback
                    var pos = h.label || [h.cx, h.cy];
                    t.setAttribute('x', pos[0]);
                    t.setAttribute('y', pos[1]);
                    // dark text on a light hold, light text on a dark one
                    t.setAttribute('fill', labelInk(h.fill));
                    t.textContent = h.id;
                    g.appendChild(t);
                });
                svg.appendChild(g);
                labelsBuilt = true;
            });
        }
        labelsBox.addEventListener('change', function () {
            buildLabels();
            var svg = document.getElementById('wall-svg');
            if (svg) svg.classList.toggle('show-labels', labelsBox.checked);
        });

        // hold interaction lives on the svg pane
        rightPane.addEventListener('click', function (e) {
            if (fixMode) return;              // drawing must not select problems
            var el = e.target.closest && e.target.closest(HOLD_SELECTOR);
            if (!el) return;
            var id = el.dataset.holdId;
            subjectId = Number(id);
            if (e.shiftKey || e.metaKey || e.ctrlKey) {
                selected.has(id) ? selected.delete(id) : selected.add(id);
            } else if (e.altKey) {
                selected.clear();
            } else {
                selected.has(id) ? selected.delete(id) : selected.add(id);
            }
            readout.textContent = 'hold ' + id + '  ·  ' + (el.dataset.hex || '') +
                '  ·  r ' + (el.dataset.r || '') + 'px';
            setStatus();
        });

        rightPane.addEventListener('pointermove', function (e) {
            var el = e.target.closest && e.target.closest(HOLD_SELECTOR);
            if (el) {
                readout.textContent = 'hold ' + el.dataset.holdId + '  ·  ' + (el.dataset.hex || '') +
                    '  ·  r ' + (el.dataset.r || '') + 'px';
            }
        });

        document.addEventListener('keydown', function (e) {
            if (e.key === 'Escape') { selected.clear(); setStatus(); }
            if (e.key === '+' || e.key === '=') left.zoomBy(1.25);
            if (e.key === '-') left.zoomBy(1 / 1.25);
            if (e.key === '0') window.__fit();
        });


        /* ---------- fix a hold: draw round it, then rebuild ---------- */
        var fixMode = false;
        var drawPts = [];
        var targetId = null;
        var drawing = false;
        var previewEl = null;
        var fixBtn = document.getElementById('fix-mode');
        var rebuildBtn = document.getElementById('rebuild');
        var cancelBtn = document.getElementById('cancel-fix');
        var restoreBtn = document.getElementById('restore');

        function setHint(text) {
            document.getElementById('readout').textContent = text;
        }

        function ensurePreview() {
            var svg = document.getElementById('wall-svg');
            if (!svg) return null;
            if (!previewEl || !previewEl.isConnected) {
                previewEl = document.createElementNS('http://www.w3.org/2000/svg', 'path');
                previewEl.setAttribute('class', 'draw-preview');
                previewEl.setAttribute('fill', 'rgba(92,195,230,0.14)');
                previewEl.setAttribute('stroke', '#5cc3e6');
                previewEl.setAttribute('stroke-width', '1.5');
                previewEl.setAttribute('vector-effect', 'non-scaling-stroke');
                svg.appendChild(previewEl);
            }
            return previewEl;
        }

        function updatePreview(closed) {
            var el = ensurePreview();
            if (!el) return;
            if (drawPts.length < 2) { el.setAttribute('d', ''); return; }
            var d = 'M ' + drawPts.map(function (p) { return p[0].toFixed(1) + ' ' + p[1].toFixed(1); }).join(' L ');
            el.setAttribute('d', closed ? d + ' Z' : d);
        }

        function toWall(e) {
            var r = rightPane.getBoundingClientRect();
            var p = window.ViewMath.toContent(right.state, e.clientX - r.left, e.clientY - r.top);
            return [p.x, p.y];
        }

        function enterFix() {
            fixMode = true;
            fixBtn.textContent = 'Stop fixing';
            drawPts = [];
            updatePreview(false);
            setHint('draw a thin line round the hold you want rebuilt, then hit Rebuild');
        }

        function leaveFix() {
            fixMode = false;
            drawing = false;
            drawPts = [];
            targetId = null;
            updatePreview(false);
            fixBtn.textContent = 'Fix a hold';
            rebuildBtn.disabled = true;
            setHint('click a hold to select it · shift-click to add · esc to clear');
            document.querySelectorAll('#wall-svg .hold.is-target')
                .forEach(function (el) { el.classList.remove('is-target'); });
        }

        function startStroke(e) {
            if (!fixMode) return false;
            // only a stroke that starts inside the wall area, not the toolbar
            if (e.button !== undefined && e.button !== 0) return false;
            drawing = true;
            drawPts = [toWall(e)];
            var hold = e.target.closest && e.target.closest('[data-hold-id]');
            if (hold) {
                targetId = Number(hold.dataset.holdId);
                document.querySelectorAll('#wall-svg .hold.is-target')
                    .forEach(function (el) { el.classList.remove('is-target'); });
                hold.classList.add('is-target');
            }
            updatePreview(false);
            setHint(targetId ? 'hold ' + targetId + ' — circle it and hit Rebuild'
                             : 'circle the hold and hit Rebuild');
            return true;
        }

        rightPane.addEventListener('pointerdown', function (e) {
            if (!startStroke(e)) return;
            if (rightPane.setPointerCapture) {
                try { rightPane.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
            }
        }, true);

        rightPane.addEventListener('pointermove', function (e) {
            if (!drawing) return;
            var p = toWall(e);
            var last = drawPts[drawPts.length - 1];
            if (Math.hypot(p[0] - last[0], p[1] - last[1]) < 1.5) return;
            drawPts.push(p);
            updatePreview(false);
        });

        rightPane.addEventListener('pointerup', function (e) {
            if (!drawing) return;
            drawing = false;
            if (drawPts.length >= 3) {
                drawPts.push(drawPts[0].slice());
                updatePreview(true);
                rebuildBtn.disabled = false;
            } else {
                drawPts = [];
                updatePreview(false);
            }
        });

        fixBtn.addEventListener('click', function () {
            if (fixMode) { leaveFix(); } else { enterFix(); }
        });
        cancelBtn.addEventListener('click', leaveFix);

        rebuildBtn.addEventListener('click', function () {
            if (!fixMode || drawPts.length < 3) return;
            var svg = document.getElementById('wall-svg');
            var vb = (svg.getAttribute('viewBox') || '').split(/[\s,]+/).map(Number);
            var W = vb[2], H = vb[3];
            rebuildBtn.disabled = true;
            rebuildBtn.textContent = 'Rebuilding…';
            setHint('rebuilding…');
            loadPhoto().then(function () {
                var crop = bboxOf(drawPts, 8, W, H);
                var pixels = grabCrop(crop[0], crop[1], crop[2], crop[3]);
                return fetch('/api/rebuild', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        id: targetId,
                        points: drawPts,
                        crop: crop,
                        pixels: toBase64(pixels)
                    })
                });
            }).then(function (res) { return res.json(); })
              .then(function (out) {
                  if (!out.ok) throw new Error(out.error || 'rebuild failed');
                  var old = svg.querySelector('[data-hold-id="' + out.id + '"]');
                  if (old) {
                      var tmp = document.createElementNS('http://www.w3.org/2000/svg', 'g');
                      tmp.innerHTML = out.group;
                      var fresh = tmp.firstElementChild;
                      fresh.classList.add('is-selected');
                      old.replaceWith(fresh);
                  }
                  subjectId = out.id;
                  document.getElementById('ask-agent').disabled = false;
                  rebuildBtn.textContent = 'Rebuild';
                  drawPts = [];
                  updatePreview(false);
                  setHint('hold ' + out.id + ' rebuilt · ' +
                          (out.hold.patches || []).length + ' colour patches · ' +
                          'draw another, or Stop fixing');
                  rebuildBtn.disabled = true;
              })
              .catch(function (err) {
                  rebuildBtn.textContent = 'Rebuild';
                  rebuildBtn.disabled = false;
                  setHint('rebuild failed: ' + err.message);
              });
        });

        restoreBtn.addEventListener('click', function () {
            if (!confirm('Put every hold back to the last saved wall?')) return;
            fetch('/api/restore', { method: 'POST' }).then(function (r) { return r.json(); })
                .then(function () { location.reload(); });
        });

        /* ---------- ask the agent about one hold ---------- */
        var agentPanel = document.getElementById('agent-panel');
        var agentLog = document.getElementById('agent-log');
        var agentInput = document.getElementById('agent-input');
        var agentHoldEl = document.getElementById('agent-hold');
        var askBtn = document.getElementById('ask-agent');
        var subjectId = null;
        var sentAt = 0;
        var pollTimer = 0;
        var lastVersion = null;

        function agentLine(kind, text) {
            var el = document.createElement('div');
            el.className = kind;
            el.textContent = text;
            agentLog.appendChild(el);
            agentLog.scrollTop = agentLog.scrollHeight;
        }

        function openAgent(id) {
            subjectId = id;
            agentHoldEl.textContent = id == null ? '—' : ('#' + id);
            agentPanel.hidden = false;
            agentInput.placeholder = drawPts.length >= 3
                ? 'what is wrong with this hold? (your outline is sent too)'
                : 'bolt in the wrong place · colour too light · shape wrong';
            agentInput.focus();
        }

        document.getElementById('agent-close').addEventListener('click', function () {
            agentPanel.hidden = true;
        });

        askBtn.addEventListener('click', function () {
            var id = subjectId || targetId || Number((selected.values().next().value) || 0) || null;
            if (!id) { setHint('select or rebuild a hold first, then ask'); return; }
            openAgent(id);
        });

        document.getElementById('agent-form').addEventListener('submit', function (e) {
            e.preventDefault();
            var msg = (agentInput.value || '').trim();
            if (!msg || !subjectId) return;
            sentAt = Date.now() / 1000;
            agentLine('me', 'you: ' + msg);
            agentInput.value = '';
            var pts = drawPts.length >= 3 ? drawPts : null;
            fetch('/api/request', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id: subjectId, message: msg, points: pts })
            }).then(function (r) { return r.json(); })
              .then(function (out) {
                  if (!out.ok) throw new Error(out.error || 'not queued');
                  agentLine('sys', 'queued hold #' + subjectId +
                                   (pts ? ' with your outline' : '') +
                                   ' — say "check the spray queue" in chat and it gets picked up');
                  startPolling();
              })
              .catch(function (err) { agentLine('sys', 'could not queue: ' + err.message); });
        });

        function startPolling() {
            if (pollTimer) return;
            pollTimer = setInterval(function () {
                fetch('/api/requests?since=' + sentAt)
                    .then(function (r) { return r.json(); })
                    .then(function (data) {
                        var done = (data.requests || []).filter(function (r) { return r.status === 'done'; });
                        if (!done.length) return;
                        done.forEach(function (rec) {
                            if (rec.reply) agentLine('them', rec.reply);
                            if (rec.changed) reloadWall();
                        });
                        clearInterval(pollTimer);
                        pollTimer = 0;
                    })
                    .catch(function () { /* keep waiting */ });
            }, 3000);
        }

        // the agent rewrites wall.svg on disk; pick that up without a reload
        function watchVersion() {
            setInterval(function () {
                fetch('/api/version').then(function (r) { return r.json(); })
                    .then(function (v) {
                        if (lastVersion && v.version !== lastVersion) reloadWall();
                        lastVersion = v.version;
                    }).catch(function () {});
            }, 5000);
        }

        function reloadWall() {
            // follow whatever outline is on screen, not the old default
            var src = window.__wallSource || 'wall.svg';
            fetch(src).then(function (r) { return r.text(); }).then(function (text) {
                var holder = document.getElementById('svg-content');
                var keep = selected;
                holder.innerHTML = text;
                var svg = holder.querySelector('svg');
                if (!svg) return;
                svg.id = 'wall-svg';
                svg.setAttribute('preserveAspectRatio', 'none');
                document.getElementById('hold-count').textContent =
                    svg.querySelectorAll('[data-hold-id]').length + ' holds';
                keep.forEach(function (id) {
                    var el = svg.querySelector('[data-hold-id="' + id + '"]');
                    if (el) el.classList.add('is-selected');
                });
                if (document.getElementById('labels').checked) {
                    labelsBuilt = false;
                    buildLabels();
                }
                lastVersion = null;
            });
        }

        document.getElementById('review-holds').addEventListener('click', function () {
            if (window.ReviewHolds) window.ReviewHolds.open();
        });

        setStatus();
        watchVersion();
        window.__sprayReady = true;
    }

    document.addEventListener('DOMContentLoaded', init);
})();
