/* the pan/zoom rules a climber would notice if they broke. run with
   node --test test/ */
const test = require('node:test');
const assert = require('node:assert');
const VM = require('../viewmath.js');

const box = { vw: 800, vh: 1000, cw: 1773, ch: 2364 };

function fitted() {
    const s = { scale: 1, x: 0, y: 0 };
    return VM.fit(box, s);
}

test('fit centres the wall and uses the tighter axis', () => {
    const s = fitted();
    // 800/1773 = 0.451, 1000/2364 = 0.423 -> height is the limit
    assert.ok(Math.abs(s.scale - 1000 / 2364) < 1e-9);
    const w = 1773 * s.scale;
    assert.ok(Math.abs(s.x - (800 - w) / 2) < 1e-6);
    assert.ok(Math.abs(s.y) < 1e-6);
});

test('the point under the cursor stays under the cursor', () => {
    const s = fitted();
    const cx = 300, cy = 400;
    const before = VM.toContent(s, cx, cy);
    VM.zoomAt(s, box, cx, cy, 1.8);
    const after = VM.toContent(s, cx, cy);
    assert.ok(Math.abs(before.x - after.x) < 0.001, `x drifted ${before.x} -> ${after.x}`);
    assert.ok(Math.abs(before.y - after.y) < 0.001, `y drifted ${before.y} -> ${after.y}`);
});

test('zooming in and straight back out returns to where it started', () => {
    const s = fitted();
    const start = { ...s };
    VM.zoomAt(s, box, 250, 600, 2);
    VM.zoomAt(s, box, 250, 600, 0.5);
    assert.ok(Math.abs(s.scale - start.scale) < 1e-9);
    assert.ok(Math.abs(s.x - start.x) < 1e-6);
    assert.ok(Math.abs(s.y - start.y) < 1e-6);
});

test('scale never exceeds the cap or drops below the floor', () => {
    const s = fitted();
    for (let i = 0; i < 40; i++) VM.zoomAt(s, box, 400, 500, 1.5);
    assert.strictEqual(s.scale, VM.MAX_SCALE);
    for (let i = 0; i < 60; i++) VM.zoomAt(s, box, 400, 500, 0.6);
    assert.ok(s.scale >= VM.minScaleFor(box) - 1e-9);
});

test('a zoomed wall cannot be dragged off screen', () => {
    const s = fitted();
    VM.zoomAt(s, box, 400, 500, 4);
    s.x = 99999; s.y = 99999;
    VM.clampPan(s, box);
    assert.ok(s.x <= VM.OVERSCROLL, 'left edge allowed past the overscroll');
    assert.ok(s.y <= VM.OVERSCROLL, 'top edge allowed past the overscroll');

    s.x = -99999; s.y = -99999;
    VM.clampPan(s, box);
    const w = box.cw * s.scale, h = box.ch * s.scale;
    assert.ok(s.x >= box.vw - w - VM.OVERSCROLL, 'right edge allowed past the overscroll');
    assert.ok(s.y >= box.vh - h - VM.OVERSCROLL, 'bottom edge allowed past the overscroll');
});

test('panning a small wall keeps it centred', () => {
    const s = fitted();
    s.scale = VM.minScaleFor(box);
    s.x = 5000; s.y = -5000;
    VM.clampPan(s, box);
    const w = box.cw * s.scale, h = box.ch * s.scale;
    assert.ok(Math.abs(s.x - (box.vw - w) / 2) <= VM.OVERSCROLL + 1e-6);
    assert.ok(Math.abs(s.y - (box.vh - h) / 2) <= VM.OVERSCROLL + 1e-6);
});

test('the two panes share geometry, so one transform describes both', () => {
    // the photo and the svg are both drawn into a 1773x2364 content box,
    // so copying the state across must land on the same wall pixel
    const left = fitted();
    const right = { ...left };
    VM.zoomAt(left, box, 120, 340, 2.5);
    right.scale = left.scale; right.x = left.x; right.y = left.y;
    const a = VM.toContent(left, 120, 340);
    const b = VM.toContent(right, 120, 340);
    assert.deepStrictEqual(a, b);
});
