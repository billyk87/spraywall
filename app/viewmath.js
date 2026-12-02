/* pan and zoom maths, kept away from the DOM so it can be tested in node.
   everything works on a {scale, x, y} state where the transform is
   translate(x,y) scale(scale) with origin 0 0. */
(function (root, factory) {
    if (typeof module === 'object' && module.exports) module.exports = factory();
    else root.ViewMath = factory();
}(typeof self !== 'undefined' ? self : this, function () {
    'use strict';

    var MAX_SCALE = 12;
    var OVERSCROLL = 120;

    function clampScale(s, min) {
        return Math.min(MAX_SCALE, Math.max(min, s));
    }

    function minScaleFor(m) {
        // let the wall shrink a bit past a fitted view but not to nothing
        return 0.55 * Math.min(m.vw / m.cw, m.vh / m.ch);
    }

    // keep the content inside the viewport, centred while it is smaller
    function clampPan(state, m) {
        var w = m.cw * state.scale, h = m.ch * state.scale;
        if (w <= m.vw) {
            var rx = (m.vw - w) / 2;
            state.x = Math.min(rx + OVERSCROLL, Math.max(rx - OVERSCROLL, state.x));
        } else {
            state.x = Math.min(OVERSCROLL, Math.max(m.vw - w - OVERSCROLL, state.x));
        }
        if (h <= m.vh) {
            var ry = (m.vh - h) / 2;
            state.y = Math.min(ry + OVERSCROLL, Math.max(ry - OVERSCROLL, state.y));
        } else {
            state.y = Math.min(OVERSCROLL, Math.max(m.vh - h - OVERSCROLL, state.y));
        }
        return state;
    }

    function fit(m, state) {
        state.scale = Math.min(m.vw / m.cw, m.vh / m.ch);
        state.x = (m.vw - m.cw * state.scale) / 2;
        state.y = (m.vh - m.ch * state.scale) / 2;
        return state;
    }

    /* zoom about a viewport point so whatever is under the cursor stays
       under the cursor. this is the one bit of maths a user notices when
       it is wrong. */
    function zoomAt(state, m, cx, cy, factor) {
        var next = clampScale(state.scale * factor, minScaleFor(m));
        var k = next / state.scale;
        state.x = cx - (cx - state.x) * k;
        state.y = cy - (cy - state.y) * k;
        state.scale = next;
        return clampPan(state, m);
    }

    // content point under a viewport point, for hit-testing and for
    // checking that the two panes agree
    function toContent(state, vx, vy) {
        return { x: (vx - state.x) / state.scale, y: (vy - state.y) / state.scale };
    }

    return {
        MAX_SCALE: MAX_SCALE,
        OVERSCROLL: OVERSCROLL,
        clampScale: clampScale,
        minScaleFor: minScaleFor,
        clampPan: clampPan,
        fit: fit,
        zoomAt: zoomAt,
        toContent: toContent
    };
}));
