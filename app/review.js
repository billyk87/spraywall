/* Reviewing holds one at a time: is this outline right?
 *
 * Compare mode shows the photo crop beside the vector crop. Mark a hold good
 * and it is locked: the server sets locked=true and nothing — not a rebuild,
 * not a later detection run — may reshape it again. Mark it wrong and the
 * vector is drawn over the photo at low opacity so you can trace the real edge.
 * You can zoom and pan while tracing, and leave a note for the agent.
 */
(function () {
    'use strict';

    var photo = null;
    var photoPromise = null;
    var photoSrc = null;

    // the review modal crops in canonical 1584x2000 space, so only the
    // rectified references are valid here; original.jpg is a different
    // projection. follow the reference picker so verdicts are made against the
    // image the user is actually looking at.
    function reviewPhotoSrc() {
        var sel = document.getElementById('ref-source');
        var src = sel && sel.value ? sel.value : '';
        return src === 'rectified_clean.jpg' ? src : 'rectified.jpg';
    }
    var holds = [];
    var order = [];
    var cursor = 0;
    var note = '';
    var single = null;          // hold id when opened from the wall
    var singleView = null;      // its 3r-padded crop, from /api/refine/<id>
    var refine = null;          // active stroke-refine session
    var epoch = 0;              // ignores a slow open()/openSingle() response

    var root, bodyEl, headEl, footEl, leftEl, rightEl, hintEl, noteEl, skipBtn;

    function el(tag, cls, text) {
        var n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text != null) n.textContent = text;
        return n;
    }

    function loadPhoto() {
        var src = reviewPhotoSrc();
        if (photoPromise && photoSrc === src) return photoPromise;
        photoSrc = src;
        photo = null;
        photoPromise = new Promise(function (resolve, reject) {
            var img = new Image();
            img.onload = function () {
                photo = document.createElement('canvas');
                photo.width = img.naturalWidth;
                photo.height = img.naturalHeight;
                photo.getContext('2d').drawImage(img, 0, 0);
                resolve(photo);
            };
            img.onerror = function () {
                photoPromise = null;      // allow a retry with another source
                reject(new Error('photo failed: ' + src));
            };
            img.src = src;
        });
        return photoPromise;
    }

    function pointsOf(d) {
        var nums = String(d).match(/-?\d+(?:\.\d+)?/g) || [];
        var out = [];
        for (var i = 0; i + 1 < nums.length; i += 2) {
            out.push([parseFloat(nums[i]), parseFloat(nums[i + 1])]);
        }
        return out;
    }

    function bboxOfHold(h) {
        var pts = pointsOf(h.d);
        var xs = pts.map(function (p) { return p[0]; });
        var ys = pts.map(function (p) { return p[1]; });
        var pad = Math.max(14, (h.r || 12) * 0.7);
        return [Math.min.apply(null, xs) - pad, Math.min.apply(null, ys) - pad,
                Math.max.apply(null, xs) - Math.min.apply(null, xs) + pad * 2,
                Math.max.apply(null, ys) - Math.min.apply(null, ys) + pad * 2];
    }

    function vectorGroup(h) {
        var NS = 'http://www.w3.org/2000/svg';
        var g = document.createElementNS(NS, 'g');
        var shape = document.createElementNS(NS, 'path');
        shape.setAttribute('d', h.d);
        shape.setAttribute('fill', h.fill);
        shape.setAttribute('stroke', h.stroke || h.fill);
        shape.setAttribute('stroke-width', '0.7');
        g.appendChild(shape);
        (h.patches || []).forEach(function (p) {
            var path = document.createElementNS(NS, 'path');
            path.setAttribute('d', p.d);
            path.setAttribute('fill', p.fill);
            g.appendChild(path);
        });
        (h.bolts || []).forEach(function (b, i) {
            [[b[2] + 2.4, '#1d2128'], [b[2] + 1.3, '#c9ccd1'],
             [b[2], (h.bolt_colours || [])[i] || '#3a3a3a']].forEach(function (rr) {
                var c = document.createElementNS(NS, 'circle');
                c.setAttribute('cx', b[0]);
                c.setAttribute('cy', b[1]);
                c.setAttribute('r', rr[0]);
                c.setAttribute('fill', rr[1]);
                g.appendChild(c);
            });
        });
        return g;
    }

    function svgFor(h, view, size, cls, backfill) {
        var NS = 'http://www.w3.org/2000/svg';
        var svg = document.createElementNS(NS, 'svg');
        svg.setAttribute('viewBox', [view[0], view[1], view[2], view[3]].join(' '));
        svg.setAttribute('width', size);
        svg.setAttribute('height', size);
        svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
        svg.setAttribute('class', cls || 'review-svg');
        if (backfill !== false) {
            var panel = document.createElementNS(NS, 'rect');
            panel.setAttribute('x', view[0]);
            panel.setAttribute('y', view[1]);
            panel.setAttribute('width', view[2]);
            panel.setAttribute('height', view[3]);
            panel.setAttribute('fill', '#14161c');
            svg.appendChild(panel);
        }
        svg.appendChild(vectorGroup(h));
        return svg;
    }

    // map between pane pixels and wall coordinates for a given view
    function mapping(view, size) {
        var scale = Math.min(size / view[2], size / view[3]);
        return {
            scale: scale,
            dx: (size - view[2] * scale) / 2,
            dy: (size - view[3] * scale) / 2
        };
    }

    // the current outline, stroked straight onto the photo crop so the single
    // hold view shows the shape over the pixels rather than beside them
    function outlineOnCanvas(ctx, d, view, m) {
        if (!ctx || !ctx.save) return;
        var chunks = String(d).split(/M/);
        ctx.save();
        ctx.translate(m.dx, m.dy);
        ctx.scale(m.scale, m.scale);
        ctx.translate(-view[0], -view[1]);
        ctx.beginPath();
        for (var ci = 0; ci < chunks.length; ci++) {
            var nums = chunks[ci].match(/-?\d+(?:\.\d+)?/g) || [];
            if (nums.length < 4) continue;
            ctx.moveTo(parseFloat(nums[0]), parseFloat(nums[1]));
            for (var i = 2; i + 1 < nums.length; i += 2) {
                ctx.lineTo(parseFloat(nums[i]), parseFloat(nums[i + 1]));
            }
            ctx.closePath();
        }
        ctx.strokeStyle = '#ffd166';
        ctx.lineWidth = 1.8 / m.scale;
        ctx.stroke();
        ctx.restore();
    }

    function photoCanvasFor(view, size, outlineHold) {
        var c = document.createElement('canvas');
        c.width = size;
        c.height = size;
        c.className = 'review-photo';
        var m = mapping(view, size);
        c._map = m;
        var ctx = c.getContext('2d');
        if (!ctx) return c;
        ctx.fillStyle = '#0e1622';
        ctx.fillRect(0, 0, size, size);
        if (photo) {
            ctx.drawImage(photo, view[0], view[1], view[2], view[3],
                          m.dx, m.dy, view[2] * m.scale, view[3] * m.scale);
            if (outlineHold) outlineOnCanvas(ctx, outlineHold.d, view, m);
        }
        return c;
    }

    function current() { return holds[order[cursor]]; }

    function paneSize() {
        return Math.min(340, Math.max(230, Math.floor((window.innerWidth - 120) / 2)));
    }

    function paint() {
        var h = current();
        if (!h) { finish(); return; }
        var view;
        if (single != null && singleView) {
            view = singleView;
        } else {
            view = bboxOfHold(h);
        }
        var size = paneSize();
        rightEl.hidden = false;
        leftEl.innerHTML = '';
        rightEl.innerHTML = '';
        leftEl.appendChild(photoCanvasFor(view, size, single != null ? h : null));
        leftEl.appendChild(el('div', 'review-cap', single != null ? 'photo · outline' : 'photo'));
        rightEl.appendChild(svgFor(h, view, size));
        rightEl.appendChild(el('div', 'review-cap', 'vector'));

        var approved = holds.filter(function (x) { return x.locked; }).length;
        if (single != null) {
            headEl.textContent = 'Hold ' + h.id + ' · refine' +
                                 (h.locked ? ' · locked' : '') + ' · 3× crop';
        } else {
            headEl.textContent = 'Hold ' + h.id + ' · ' + approved + ' approved · ' +
                                 (cursor + 1) + '/' + order.length;
        }
        if (skipBtn) skipBtn.textContent = single != null ? 'Close' : 'Skip';
        hintEl.textContent = '';
        noteEl.value = '';
        note = '';
        footEl.hidden = false;
        bodyEl.className = '';
        noteEl.hidden = false;
        loadPhoto().then(function () {
            if (!leftEl.querySelector('.review-photo')) return;
            var again = photoCanvasFor(view, size, single != null ? h : null);
            var old = leftEl.querySelector('.review-photo');
            if (old) old.replaceWith(again);
        }).catch(function () {});
    }

    function send(verdict, points) {
        var h = current();
        if (!h) return;
        var payload = { id: h.id, verdict: verdict, note: (noteEl.value || '').trim() };
        if (points) payload.points = points;
        fetch('/api/review', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
        }).then(function (r) { return r.json(); }).then(function (out) {
            if (!out.ok) throw new Error(out.error || 'not saved');
            h.locked = true;
            h.d = out.hold.d;
            h.review = out.hold.review;
            if (single != null) {
                root.hidden = true;
                return;
            }
            cursor += 1;
            paint();
        }).catch(function (err) {
            hintEl.textContent = 'could not save: ' + err.message;
        });
    }

    /* ---------- drawing, with zoom and pan ---------- */

    function enterDraw() {
        var h = current();
        var size = Math.min(600, Math.max(320, Math.floor(window.innerWidth - 140)));
        var view = bboxOfHold(h);
        var start = view.slice();
        var points = [];
        var isDrawing = false;
        var panning = false;
        var lastPan = null;

        bodyEl.className = 'drawing';
        leftEl.innerHTML = '';
        rightEl.innerHTML = '';
        footEl.hidden = true;

        var wrap = el('div', 'review-draw');
        wrap.style.width = size + 'px';
        wrap.style.height = size + 'px';

        var canvas = null;
        var overlay = null;
        var sketch = null;
        var line = null;

        function render() {
            var m = mapping(view, size);
            if (!canvas) {
                canvas = document.createElement('canvas');
                canvas.width = size;
                canvas.height = size;
                canvas.className = 'review-photo';
                wrap.appendChild(canvas);
                overlay = document.createElement('div');
                overlay.className = 'review-overlay';
                wrap.appendChild(overlay);
                sketch = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
                sketch.setAttribute('class', 'review-sketch');
                sketch.setAttribute('width', size);
                sketch.setAttribute('height', size);
                sketch.setAttribute('preserveAspectRatio', 'xMidYMid meet');
                line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
                line.setAttribute('stroke', '#5cc3e6');
                line.setAttribute('stroke-width', '1.6');
                line.setAttribute('fill', 'rgba(92,195,230,0.18)');
                line.setAttribute('vector-effect', 'non-scaling-stroke');
                sketch.appendChild(line);
                wrap.appendChild(sketch);
            }
            canvas._map = m;
            var ctx = canvas.getContext('2d');
            if (ctx) {
                ctx.fillStyle = '#0e1622';
                ctx.fillRect(0, 0, size, size);
                if (photo) {
                    ctx.drawImage(photo, view[0], view[1], view[2], view[3],
                                  m.dx, m.dy, view[2] * m.scale, view[3] * m.scale);
                }
            }
            overlay.innerHTML = '';
            overlay.appendChild(svgFor(h, view, size, 'review-svg review-flat', false));
            var vb = [view[0], view[1], view[2], view[3]].join(' ');
            sketch.setAttribute('viewBox', vb);
            redraw(false);
        }

        function redraw(closed) {
            if (!line) return;
            if (points.length < 2) { line.setAttribute('d', ''); return; }
            var d = 'M ' + points.map(function (p) {
                return p[0].toFixed(1) + ' ' + p[1].toFixed(1);
            }).join(' L ');
            line.setAttribute('d', closed ? d + ' Z' : d);
        }

        function toWall(e) {
            var r = wrap.getBoundingClientRect();
            var m = canvas._map;
            return [view[0] + (e.clientX - r.left - m.dx) / m.scale,
                    view[1] + (e.clientY - r.top - m.dy) / m.scale];
        }

        function zoomAt(e, factor) {
            var r = wrap.getBoundingClientRect();
            var m = canvas._map;
            var wx = view[0] + (e.clientX - r.left - m.dx) / m.scale;
            var wy = view[1] + (e.clientY - r.top - m.dy) / m.scale;
            var w = Math.max(8, Math.min(600, view[2] / factor));
            var k = w / view[2];
            view[2] = w;
            view[3] = view[3] * k;
            view[0] = wx - (wx - view[0]) * k;
            view[1] = wy - (wy - view[1]) * k;
            render();
        }

        wrap.addEventListener('wheel', function (e) {
            e.preventDefault();
            zoomAt(e, e.deltaY < 0 ? 1.18 : 1 / 1.18);
        }, { passive: false });

        wrap.addEventListener('pointerdown', function (e) {
            e.preventDefault();
            if (wrap.setPointerCapture) {
                try { wrap.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
            }
            if (e.shiftKey) {                 // shift-drag moves the view
                panning = true;
                lastPan = { x: e.clientX, y: e.clientY };
                return;
            }
            isDrawing = true;
            points = [toWall(e)];
            redraw(false);
        });

        wrap.addEventListener('pointermove', function (e) {
            if (panning && lastPan) {
                var m = canvas._map;
                view[0] -= (e.clientX - lastPan.x) / m.scale;
                view[1] -= (e.clientY - lastPan.y) / m.scale;
                lastPan = { x: e.clientX, y: e.clientY };
                render();
                return;
            }
            if (!isDrawing) return;
            if (e.buttons === 0) { endStroke(); return; }   // button released outside
            var p = toWall(e);
            var last = points[points.length - 1];
            if (Math.hypot(p[0] - last[0], p[1] - last[1]) < 0.6) return;
            points.push(p);
            redraw(false);
        });

        function endStroke() {
            if (!isDrawing) { panning = false; lastPan = null; return; }
            isDrawing = false;
            if (points.length >= 3) {
                if (points[0][0] !== points[points.length - 1][0] ||
                    points[0][1] !== points[points.length - 1][1]) {
                    points.push(points[0].slice());
                }
                redraw(true);
                hintEl.textContent = 'outline drawn — Save, or keep zooming to refine';
            }
        }

        // a release anywhere ends the stroke, not just one over the pane
        window.addEventListener('pointerup', endStroke);
        window.addEventListener('pointercancel', endStroke);

        leftEl.appendChild(wrap);
        leftEl.appendChild(el('div', 'review-cap',
            'wheel zooms · shift-drag moves · drag to trace the edge'));

        var tools = el('div', 'review-tools');
        function tool(label, fn, title) {
            var b = el('button', null, label);
            if (title) b.title = title;
            b.addEventListener('click', fn);
            tools.appendChild(b);
            return b;
        }
        tool('−', function () {
            zoomAt({ clientX: wrap.getBoundingClientRect().left + size / 2,
                     clientY: wrap.getBoundingClientRect().top + size / 2 }, 1 / 1.25);
        }, 'zoom out');
        tool('+', function () {
            zoomAt({ clientX: wrap.getBoundingClientRect().left + size / 2,
                     clientY: wrap.getBoundingClientRect().top + size / 2 }, 1.25);
        }, 'zoom in');
        tool('Fit', function () { view = start.slice(); render(); }, 'reset the view');
        tool('Undo point', function () {
            points.pop();
            redraw(false);
        }, 'remove the last point');
        tool('Clear', function () { points = []; redraw(false); }, 'start the line again');
        leftEl.appendChild(tools);

        var bar = el('div', 'review-foot');
        var save = el('button', 'primary', 'Save outline');
        save.addEventListener('click', function () {
            if (points.length < 3) {
                hintEl.textContent = 'trace round the hold first';
                return;
            }
            window.removeEventListener('pointerup', endStroke);
            window.removeEventListener('pointercancel', endStroke);
            send('redrawn', points);
        });
        var cancel = el('button', null, 'Cancel');
        cancel.addEventListener('click', function () {
            window.removeEventListener('pointerup', endStroke);
            window.removeEventListener('pointercancel', endStroke);
            paint();
        });
        bar.appendChild(save);
        bar.appendChild(cancel);
        leftEl.appendChild(bar);

        render();
    }

    /* ---------- refine with include / exclude strokes ---------- */

    function dOf(pts, close) {
        if (!pts || pts.length < 2) return '';
        var s = 'M ' + pts.map(function (p) {
            return p[0].toFixed(1) + ' ' + p[1].toFixed(1);
        }).join(' L ');
        return close ? s + ' Z' : s;
    }

    function pathOfPolygon(poly) {
        return dOf(poly, true);
    }

    function median(xs) {
        if (!xs.length) return 0;
        var a = xs.slice().sort(function (p, q) { return p - q; });
        return a[Math.floor(a.length / 2)];
    }

    function b64(bytes) {
        var s = '', chunk = 0x8000;
        for (var i = 0; i < bytes.length; i += chunk) {
            s += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
        }
        return btoa(s);
    }

    function offsetPolyline(pts, d) {
        if (pts.length < 2) return pts.slice();
        var out = [];
        for (var i = 0; i < pts.length; i++) {
            var a = pts[Math.max(0, i - 1)];
            var b = pts[Math.min(pts.length - 1, i + 1)];
            var dx = b[0] - a[0], dy = b[1] - a[1];
            var len = Math.hypot(dx, dy) || 1;
            out.push([pts[i][0] - dy / len * d, pts[i][1] + dx / len * d]);
        }
        return out;
    }

    // turn one centreline + a canonical radius into parallel lines, so the
    // server's 1 px seed is as wide as the brush the user sees
    function thicken(pts, radius) {
        if (!pts || !pts.length) return [];
        var r = Math.max(0.5, radius || 0.5);
        if (pts.length < 2) {
            var p = pts[0];
            return [
                [[p[0] - r, p[1]], [p[0] + r, p[1]]],
                [[p[0], p[1] - r], [p[0], p[1] + r]]
            ];
        }
        if (r <= 1.05) return [pts];
        var n = Math.min(10, Math.max(1, Math.round(r / 1.2)));
        var out = [];
        for (var i = -n; i <= n; i++) out.push(offsetPolyline(pts, i * r / n));
        return out;
    }

    function thin(pts) {
        if (!pts.length) return pts;
        var out = [pts[0]];
        for (var i = 1; i < pts.length; i++) {
            var q = out[out.length - 1], p = pts[i];
            if (Math.hypot(p[0] - q[0], p[1] - q[1]) >= 0.8) out.push(p);
        }
        return out;
    }

    function enterStrokeRefine(h) {
        if (!h || refine) return;
        var my = ++epoch;
        bodyEl.className = 'refining';
        rightEl.hidden = true;
        leftEl.innerHTML = '';
        rightEl.innerHTML = '';
        footEl.hidden = true;
        noteEl.hidden = true;
        var loading = el('p', 'review-hint', 'preparing the crop…');
        leftEl.appendChild(loading);
        hintEl.textContent = '';

        Promise.all([
            loadPhoto(),
            fetch('/api/refine/' + encodeURIComponent(h.id)).then(function (r) {
                return r.json();
            })
        ]).then(function (res) {
            if (my !== epoch) return;
            var info = res[1];
            if (!info.ok) throw new Error(info.error || 'could not load the crop');
            if (refine) return;
            start(info);
        }).catch(function (err) {
            loading.textContent = 'refine unavailable: ' + err.message;
        });

        function start(info) {
            var NS = 'http://www.w3.org/2000/svg';
            var crop = info.crop;
            var x0 = crop[0], y0 = crop[1], cw = crop[2], ch = crop[3];
            var size = Math.min(640, Math.max(320, Math.floor(window.innerWidth - 140)));
            var map = mapping(crop, size);
            var dpr = Math.min(2, window.devicePixelRatio || 1);
            var radiusOf = function () {
                return Math.max(0.5, (session.brush / 2) / map.scale);
            };

            leftEl.innerHTML = '';
            var panel = el('div', 'refine-panel');
            var wrap = el('div', 'refine-wrap');
            wrap.style.width = size + 'px';
            wrap.style.height = size + 'px';

            var canvas = document.createElement('canvas');
            canvas.className = 'refine-canvas';
            canvas.width = Math.round(size * dpr);
            canvas.height = Math.round(size * dpr);
            canvas.style.width = size + 'px';
            canvas.style.height = size + 'px';
            var ctx = canvas.getContext('2d');
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
            ctx.fillStyle = '#0b1014';
            ctx.fillRect(0, 0, size, size);
            ctx.drawImage(photo, x0, y0, cw, ch, map.dx, map.dy,
                          cw * map.scale, ch * map.scale);
            wrap.appendChild(canvas);

            var svg = document.createElementNS(NS, 'svg');
            svg.setAttribute('class', 'refine-svg');
            svg.setAttribute('width', size);
            svg.setAttribute('height', size);
            svg.setAttribute('viewBox', [x0, y0, cw, ch].join(' '));
            svg.setAttribute('preserveAspectRatio', 'xMidYMid meet');
            var outline = document.createElementNS(NS, 'path');
            outline.setAttribute('class', 'refine-outline');
            outline.setAttribute('fill', 'rgba(255,209,102,0.10)');
            outline.setAttribute('fill-rule', 'evenodd');
            outline.setAttribute('stroke', '#ffd166');
            outline.setAttribute('stroke-width', '1.6');
            outline.setAttribute('vector-effect', 'non-scaling-stroke');
            var strokesG = document.createElementNS(NS, 'g');
            var live = document.createElementNS(NS, 'path');
            live.setAttribute('fill', 'none');
            live.setAttribute('stroke', '#39d98a');
            live.setAttribute('stroke-linecap', 'round');
            live.setAttribute('stroke-linejoin', 'round');
            live.setAttribute('opacity', '0.55');
            var cursorEl = document.createElementNS(NS, 'circle');
            cursorEl.setAttribute('fill', 'none');
            cursorEl.setAttribute('stroke', 'rgba(255,255,255,0.85)');
            cursorEl.setAttribute('stroke-width', String(1 / map.scale));
            cursorEl.style.display = 'none';
            svg.appendChild(outline);
            svg.appendChild(strokesG);
            svg.appendChild(live);
            svg.appendChild(cursorEl);
            wrap.appendChild(svg);

            // the crop pixels go to the server once per session
            var off = document.createElement('canvas');
            off.width = cw;
            off.height = ch;
            var octx = off.getContext('2d', { willReadFrequently: true });
            octx.drawImage(photo, x0, y0, cw, ch, 0, 0, cw, ch);
            var data = octx.getImageData(0, 0, cw, ch).data;
            var rgb = new Uint8Array(cw * ch * 3);
            for (var i = 0, j = 0; i < data.length; i += 4) {
                rgb[j++] = data[i];
                rgb[j++] = data[i + 1];
                rgb[j++] = data[i + 2];
            }

            var session = {
                id: h.id,
                crop: crop,
                base: info.polygon,
                polygon: info.polygon,
                holes: info.holes || [],
                d: info.d || pathOfPolygon(info.polygon),
                b64: b64(rgb),
                strokes: [],
                kind: 'plus',
                brush: 10,
                busy: false,
                pending: false,
                times: [],
                serverMs: null,
                rtt: null,
                cleanup: null
            };
            refine = session;

            var plusBtn = el('button', 'refine-brush plus is-active', '● include (g)');
            var minusBtn = el('button', 'refine-brush minus', '● exclude (r)');
            plusBtn.type = 'button';
            minusBtn.type = 'button';
            var range = document.createElement('input');
            range.type = 'range';
            range.min = '4';
            range.max = '20';
            range.value = '10';
            range.className = 'refine-range';
            range.setAttribute('aria-label', 'brush size in screen pixels');
            var rangeVal = el('span', 'refine-val', '10 px');
            var undoBtn = el('button', null, 'Undo stroke');
            var clearBtn = el('button', null, 'Clear strokes');
            var acceptBtn = el('button', 'primary', 'Accept');
            var cancelBtn = el('button', null, 'Cancel');
            [undoBtn, clearBtn, acceptBtn, cancelBtn].forEach(function (b) {
                b.type = 'button';
            });

            var tools = el('div', 'refine-bar');
            tools.appendChild(plusBtn);
            tools.appendChild(minusBtn);
            tools.appendChild(range);
            tools.appendChild(rangeVal);
            var actions = el('div', 'refine-foot');
            actions.appendChild(undoBtn);
            actions.appendChild(clearBtn);
            actions.appendChild(acceptBtn);
            actions.appendChild(cancelBtn);
            var statusEl = el('div', 'refine-status', 'paint green to keep, red to drop');
            var timingEl = el('div', 'refine-timing', 'waiting for the first stroke');

            panel.appendChild(wrap);
            panel.appendChild(tools);
            panel.appendChild(actions);
            panel.appendChild(statusEl);
            panel.appendChild(timingEl);
            leftEl.appendChild(panel);
            leftEl.appendChild(el('div', 'review-cap',
                'native crop · drag to paint · g / r switch brush'));

            var drawing = false;
            var draft = null;
            var lastPoint = null;

            function toCanonical(e) {
                var r = wrap.getBoundingClientRect();
                return [crop[0] + (e.clientX - r.left - map.dx) / map.scale,
                        crop[1] + (e.clientY - r.top - map.dy) / map.scale];
            }

            function moveCursor(p) {
                lastPoint = p;
                if (!p) {
                    cursorEl.style.display = 'none';
                    return;
                }
                cursorEl.style.display = '';
                cursorEl.setAttribute('cx', p[0]);
                cursorEl.setAttribute('cy', p[1]);
                cursorEl.setAttribute('r', Math.max(1, (session.brush / 2) / map.scale));
            }

            function renderOutline() {
                outline.setAttribute('d', session.d || pathOfPolygon(session.polygon));
            }

            function renderStrokes() {
                strokesG.innerHTML = '';
                session.strokes.forEach(function (s) {
                    var p = document.createElementNS(NS, 'path');
                    p.setAttribute('d', dOf(s.pts, false));
                    p.setAttribute('fill', 'none');
                    p.setAttribute('stroke', s.kind === 'plus' ? '#39d98a' : '#ff5d5d');
                    p.setAttribute('stroke-width', Math.max(0.8, s.radius * 2));
                    p.setAttribute('stroke-linecap', 'round');
                    p.setAttribute('stroke-linejoin', 'round');
                    p.setAttribute('opacity', '0.55');
                    strokesG.appendChild(p);
                });
            }

            function pack(kind) {
                var out = [];
                session.strokes.forEach(function (s) {
                    if (s.kind !== kind) return;
                    thicken(s.pts, s.radius).forEach(function (line) {
                        out.push(line.map(function (p) {
                            return [Math.round(p[0] * 10) / 10, Math.round(p[1] * 10) / 10];
                        }));
                    });
                });
                return out;
            }

            function updateStatus() {
                var n = session.strokes.length;
                var green = session.strokes.filter(function (s) {
                    return s.kind === 'plus';
                }).length;
                statusEl.textContent = n + (n === 1 ? ' stroke' : ' strokes') +
                    (n ? ' · ' + green + ' include · ' + (n - green) + ' exclude' : '') +
                    (session.busy ? ' · solving…' : '') +
                    (session.pending ? ' · queued' : '');
                if (session.serverMs != null) {
                    timingEl.textContent = 'recompute ' + session.serverMs.toFixed(1) +
                        ' ms server · ' + Math.round(session.rtt) + ' ms round trip' +
                        ' · median ' + median(session.times).toFixed(1) + ' ms over ' +
                        session.times.length;
                } else {
                    timingEl.textContent = 'waiting for the first stroke';
                }
            }

            function requestSolve() {
                if (!refine || refine !== session) return;
                if (session.busy) {
                    session.pending = true;
                    updateStatus();
                    return;
                }
                session.busy = true;
                updateStatus();
                var t0 = performance.now();
                fetch('/api/refine', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        id: session.id,
                        crop: session.crop,
                        pixels: session.b64,
                        base: session.base,
                        plus: pack('plus'),
                        minus: pack('minus'),
                        radius: 1
                    })
                }).then(function (r) { return r.json(); }).then(function (out) {
                    if (!out.ok) throw new Error(out.error || 'refine failed');
                    if (!refine || refine !== session) return;
                    session.polygon = out.polygon || session.polygon;
                    session.holes = out.holes || [];
                    session.d = out.d || pathOfPolygon(session.polygon);
                    session.serverMs = Number(out.elapsed_ms) || 0;
                    session.rtt = performance.now() - t0;
                    session.times.push(session.serverMs);
                    session.busy = false;
                    renderOutline();
                    updateStatus();
                    if (session.pending) {
                        session.pending = false;
                        requestSolve();
                    }
                }).catch(function (err) {
                    if (!refine || refine !== session) return;
                    session.busy = false;
                    session.pending = false;
                    timingEl.textContent = 'recompute failed: ' + err.message;
                    updateStatus();
                });
            }

            function updateLive() {
                live.setAttribute('d', draft ? dOf(draft.pts, false) : '');
                if (draft) {
                    live.setAttribute('stroke', draft.kind === 'plus' ? '#39d98a' : '#ff5d5d');
                    live.setAttribute('stroke-width', Math.max(0.8, draft.radius * 2));
                }
            }

            function finishStroke() {
                if (!drawing) return;
                drawing = false;
                var st = draft;
                draft = null;
                updateLive();
                if (!st || !st.pts.length) return;
                session.strokes.push({ kind: st.kind, pts: thin(st.pts), radius: st.radius });
                renderStrokes();
                requestSolve();
            }

            function onUp() {
                if (drawing) finishStroke();
            }

            wrap.addEventListener('pointerdown', function (e) {
                if (e.button !== 0) return;
                e.preventDefault();
                if (wrap.setPointerCapture) {
                    try { wrap.setPointerCapture(e.pointerId); } catch (err) { /* ignore */ }
                }
                drawing = true;
                draft = { kind: session.kind, radius: radiusOf(), pts: [toCanonical(e)] };
                updateLive();
            });

            wrap.addEventListener('pointermove', function (e) {
                var p = toCanonical(e);
                moveCursor(p);
                if (!drawing || !draft) return;
                var last = draft.pts[draft.pts.length - 1];
                if (Math.hypot(p[0] - last[0], p[1] - last[1]) < 1.2 / map.scale) return;
                draft.pts.push(p);
                updateLive();
            });

            wrap.addEventListener('pointerleave', function () {
                if (!drawing) moveCursor(null);
            });

            window.addEventListener('pointerup', onUp);
            window.addEventListener('pointercancel', onUp);

            function setKind(kind) {
                session.kind = kind;
                plusBtn.classList.toggle('is-active', kind === 'plus');
                minusBtn.classList.toggle('is-active', kind === 'minus');
            }

            function cancel() {
                if (!refine || refine !== session) return;
                session.cleanup();
                refine = null;
                bodyEl.className = '';
                rightEl.hidden = false;
                noteEl.hidden = false;
                paint();
            }

            plusBtn.addEventListener('click', function () { setKind('plus'); });
            minusBtn.addEventListener('click', function () { setKind('minus'); });
            range.addEventListener('input', function () {
                session.brush = Number(range.value) || 10;
                rangeVal.textContent = session.brush + ' px';
                if (lastPoint) moveCursor(lastPoint);
            });
            undoBtn.addEventListener('click', function () {
                if (!session.strokes.length) return;
                session.strokes.pop();
                renderStrokes();
                requestSolve();
            });
            clearBtn.addEventListener('click', function () {
                if (!session.strokes.length) return;
                session.strokes = [];
                renderStrokes();
                requestSolve();
            });
            acceptBtn.addEventListener('click', doAccept);
            cancelBtn.addEventListener('click', cancel);

            function swapWall(out) {
                var wall = document.getElementById('wall-svg');
                if (wall) {
                    var old = wall.querySelector('[data-hold-id="' + out.id + '"]');
                    if (old) {
                        var tmp = document.createElementNS(NS, 'g');
                        tmp.innerHTML = out.group;
                        var fresh = tmp.firstElementChild;
                        if (fresh) old.replaceWith(fresh);
                    }
                }
                for (var i = 0; i < holds.length; i++) {
                    if (holds[i].id !== out.id) continue;
                    holds[i].d = out.hold.d;
                    holds[i].cx = out.hold.cx;
                    holds[i].cy = out.hold.cy;
                    holds[i].r = out.hold.r;
                    holds[i].label = out.hold.label;
                    holds[i].locked = out.hold.locked;
                    holds[i].shape = out.hold.shape;
                    holds[i].review = out.hold.review;
                    break;
                }
            }

            function doAccept() {
                if (!refine || refine !== session) return;
                if (session.busy) {
                    setTimeout(doAccept, 80);
                    return;
                }
                acceptBtn.disabled = true;
                acceptBtn.textContent = 'Saving…';
                fetch('/api/refine/accept', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({
                        id: session.id,
                        polygon: session.polygon,
                        holes: session.holes,
                        strokes: {
                            plus: pack('plus'),
                            minus: pack('minus'),
                            radius: 1
                        }
                    })
                }).then(function (r) { return r.json(); }).then(function (out) {
                    if (!out.ok) throw new Error(out.error || 'not saved');
                    swapWall(out);
                    var readout = document.getElementById('readout');
                    if (readout) {
                        readout.textContent = 'hold ' + out.id + ' refined · ' +
                            session.strokes.length + ' strokes · ' +
                            (session.serverMs == null ? '—' : session.serverMs + ' ms');
                    }
                    session.cleanup();
                    refine = null;
                    bodyEl.className = '';
                    noteEl.hidden = false;
                    root.hidden = true;
                }).catch(function (err) {
                    acceptBtn.disabled = false;
                    acceptBtn.textContent = 'Accept';
                    timingEl.textContent = 'could not save: ' + err.message;
                });
            }

            function onKey(e) {
                if (e.key === 'Escape') {
                    e.preventDefault();
                    e.stopPropagation();
                    cancel();
                    return;
                }
                if (e.target && e.target.tagName === 'TEXTAREA') return;
                if (e.target && e.target.tagName === 'INPUT' && e.target.type !== 'range') return;
                if (e.key === 'g') {
                    setKind('plus');
                    e.preventDefault();
                    e.stopPropagation();
                } else if (e.key === 'r') {
                    setKind('minus');
                    e.preventDefault();
                    e.stopPropagation();
                }
            }
            document.addEventListener('keydown', onKey, true);

            session.cleanup = function () {
                window.removeEventListener('pointerup', onUp);
                window.removeEventListener('pointercancel', onUp);
                document.removeEventListener('keydown', onKey, true);
            };

            renderOutline();
            renderStrokes();
            updateStatus();
        }
    }

    function finish() {
        headEl.textContent = 'All reviews done';
        leftEl.innerHTML = '';
        rightEl.innerHTML = '';
        leftEl.appendChild(el('p', 'review-done', 'Every hold has been reviewed.'));
    }

    function open() {
        if (!root) build();
        if (refine) { refine.cleanup(); refine = null; }
        var my = ++epoch;
        single = null;
        singleView = null;
        root.hidden = false;
        fetch('holds.json').then(function (r) { return r.json(); }).then(function (data) {
            if (my !== epoch) return;
            holds = data.holds;
            fetch('scripts/boundary_score.json').then(function (r) {
                return r.ok ? r.json() : {};
            }).catch(function () { return {}; }).then(function (sc) {
                if (my !== epoch) return;
                var scores = sc || {};
                order = holds.map(function (h, i) {
                    var s = scores[String(h.id)] || { swell: 0, clip: 0 };
                    return { i: i, bad: Math.max(s.swell || 0, s.clip || 0), id: h.id };
                }).filter(function (o) { return !holds[o.i].locked; })
                  .sort(function (a, b) { return b.bad - a.bad || a.id - b.id; })
                  .map(function (o) { return o.i; });
                cursor = 0;
                paint();
                loadPhoto().then(function () {
                    if (my !== epoch || bodyEl.className) return;
                    paint();
                }).catch(function () {});
            });
        });
    }

    // open one hold (from the wall) instead of the queue; the review modal's
    // photo/vector panes show the same 3r-padded crop the stroke tool uses
    function openSingle(id) {
        if (!root) build();
        if (refine) { refine.cleanup(); refine = null; }
        var my = ++epoch;
        single = Number(id);
        singleView = null;
        root.hidden = false;
        bodyEl.className = '';
        rightEl.hidden = false;
        footEl.hidden = false;
        noteEl.hidden = false;
        leftEl.innerHTML = '';
        fetch('holds.json').then(function (r) { return r.json(); }).then(function (data) {
            if (my !== epoch) return;
            holds = data.holds;
            var idx = -1;
            for (var i = 0; i < holds.length; i++) {
                if (holds[i].id === single) { idx = i; break; }
            }
            if (idx < 0) throw new Error('no hold ' + id);
            order = [idx];
            cursor = 0;
            return fetch('/api/refine/' + encodeURIComponent(single))
                .then(function (r) { return r.json(); })
                .then(function (info) {
                    if (my !== epoch) return;
                    if (info && info.ok && info.crop) singleView = info.crop;
                }).catch(function () { /* fall back to the tight bbox */ });
        }).then(function () {
            if (my !== epoch) return;
            paint();
        }).catch(function (err) {
            if (my !== epoch) return;
            hintEl.textContent = 'could not open hold ' + id + ': ' + err.message;
        });
    }

    function closeReview() {
        epoch += 1;
        if (refine) {
            refine.cleanup();
            refine = null;
        }
        if (bodyEl) bodyEl.className = '';
        if (rightEl) rightEl.hidden = false;
        if (noteEl) noteEl.hidden = false;
        if (root) root.hidden = true;
    }

    function build() {
        root = el('div', 'review-modal');
        root.hidden = true;
        root.setAttribute('role', 'dialog');
        root.setAttribute('aria-label', 'Review hold outlines');

        var top = el('header');
        headEl = el('span', 'review-head', 'Review');
        var close = el('button', 'review-close', '×');
        close.type = 'button';
        close.setAttribute('aria-label', 'Close review');
        close.addEventListener('click', function (e) {
            e.preventDefault();
            e.stopPropagation();
            closeReview();
        });
        top.appendChild(headEl);
        top.appendChild(close);

        bodyEl = el('div', 'review-body');
        leftEl = el('div', 'review-pane');
        rightEl = el('div', 'review-pane');
        bodyEl.appendChild(leftEl);
        bodyEl.appendChild(rightEl);

        noteEl = document.createElement('input');
        noteEl.className = 'review-note';
        noteEl.placeholder = 'note for this hold — bolt holes in wrong place, colour too light…';
        noteEl.addEventListener('input', function () { note = noteEl.value; });

        footEl = el('div', 'review-foot');
        var good = el('button', 'primary', 'Good — lock it');
        good.addEventListener('click', function () { send('good'); });
        var draw = el('button', null, 'Draw the outline');
        draw.addEventListener('click', function () {
            var typed = (noteEl.value || '').trim();
            enterDraw();
            hintEl.textContent = typed ? 'note kept: ' + typed : '';
        });
        var refineBtn = el('button', null, 'Refine with strokes');
        refineBtn.addEventListener('click', function () {
            var h = current();
            if (h && !refine) enterStrokeRefine(h);
        });
        skipBtn = el('button', null, 'Skip');
        skipBtn.addEventListener('click', function () {
            if (single != null) { closeReview(); return; }
            cursor += 1;
            paint();
        });
        footEl.appendChild(good);
        footEl.appendChild(draw);
        footEl.appendChild(refineBtn);
        footEl.appendChild(skipBtn);

        hintEl = el('p', 'review-hint', '');

        root.appendChild(top);
        root.appendChild(bodyEl);
        root.appendChild(footEl);
        root.appendChild(noteEl);
        root.appendChild(hintEl);
        document.body.appendChild(root);

        document.addEventListener('keydown', function (e) {
            if (root.hidden) return;
            if (refine) return;              // the stroke editor owns g / r / esc
            if (e.target === noteEl || e.target.tagName === 'INPUT') return;
            if (e.key === 'g') send('good');
            if (e.key === 'd') enterDraw();
            if (e.key === 's') {
                if (single != null) { closeReview(); return; }
                cursor += 1;
                paint();
            }
            if (e.key === 'Escape') closeReview();
        });
    }

    window.ReviewHolds = {
        open: function () {
            if (!root) build();
            root.hidden = false;
            open();
        },
        refine: function (id) {
            openSingle(id);
        }
    };

    // clicking a hold opens its crop; shift/ctrl-click still just multi-selects
    function wireWall() {
        var button = document.getElementById('refine-selected');
        if (button) {
            button.addEventListener('click', function () {
                var hit = document.querySelector('#wall-svg .hold.is-selected');
                if (!hit) {
                    var readout = document.getElementById('readout');
                    if (readout) readout.textContent = 'select one hold first, then Refine hold';
                    return;
                }
                openSingle(Number(hit.dataset.holdId));
            });
        }
        // a pan ends with a click too: only open on a real tap
        var down = null;
        document.addEventListener('pointerdown', function (e) {
            var wall = e.target.closest && e.target.closest('#svg-viewport');
            if (!wall) { down = null; return; }
            down = {
                x: e.clientX, y: e.clientY, t: Date.now(),
                hold: !!(e.target.closest && e.target.closest('#wall-svg [data-hold-id]'))
            };
        }, true);
        document.addEventListener('click', function (e) {
            if (root && !root.hidden) return;
            if (e.shiftKey || e.ctrlKey || e.metaKey || e.altKey) return;
            var hit = e.target.closest && e.target.closest('#wall-svg [data-hold-id]');
            if (!hit) return;
            var fix = document.getElementById('fix-mode');
            if (fix && fix.textContent === 'Stop fixing') return;
            var src = document.getElementById('outline-src');
            if (src && src.value !== 'wall.svg') return;   // variants are read-only
            if (down) {
                var moved = Math.hypot(e.clientX - down.x, e.clientY - down.y);
                var held = Date.now() - down.t;
                var onHold = down.hold;
                down = null;
                if (!onHold || moved > 8 || held > 700) return;
            }
            openSingle(Number(hit.dataset.holdId));
        }, false);
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', wireWall);
    } else {
        wireWall();
    }
}());
