/*
 * Split view, side panel and composer (components side_panel and composer of
 * contract/patterns/), loaded with assets.side_panel (contract/shell/shell.md section 9).
 * No dependencies, no inline script, no inline style: a width is set through the CSS
 * object model as --pk-side-w on the split.
 *
 * 1. Marks the document with data-pk-side-panel; launcher, close button and resize edge
 *    show only from then on.
 * 2. [data-pk-side-open] and [data-pk-side-close] open and close the panel they control:
 *    data-pk-side of the split becomes open or closed, the focus moves into the panel (its
 *    composer field, else its close button) or back to the launcher.
 * 3. The resize edge (role="separator") sets the width of the panel with the pointer and
 *    the keyboard: arrow keys 16 px, with Shift 64 px, Home and End the narrowest and the
 *    widest width, a double click the width of the stylesheet again. aria-valuenow follows.
 * 4. With data-pk-area on the split, width and closed state are kept per device in
 *    localStorage under "pk.side-panel.<area>": layout only, never content. Splits the
 *    module renders later get their kept state as soon as they appear.
 * 5. Composer: the field grows with its text; with data-pk-send-on-enter the Enter key sends
 *    (requestSubmit, so the module's submit handler runs) and Shift and Enter start a new
 *    line.
 * 6. Every change fires the event "pk:side-panel" on the split, with {area, open, width}.
 *    window.pkSidePanel.open(el), close(el) and fit(textarea) do the same from a console.
 */
(function () {
  "use strict";

  var SPLIT = ".pk-split";
  var PANEL = ".pk-side-panel";
  var EDGE = ".pk-side-resize";
  var FIELD = ".pk-composer textarea";
  var STORE = "pk.side-panel.";
  var STEP = 16;
  var BIG_STEP = 64;
  var MIN = 288;
  var MAX = 896;
  var WIDE = "(min-width: 48rem)";
  var AREA = /^[a-z][a-z0-9_-]{0,63}$/;

  var UNSIZED = {
    getBoundingClientRect: function () {
      return { width: 0 };
    }
  };

  var doc = window.document;
  var root = doc.documentElement;
  var known = typeof WeakSet === "function" ? new WeakSet() : null;

  function splitOf(el) {
    return el && el.closest ? el.closest(SPLIT) : null;
  }

  function byControl(el) {
    var id = el.getAttribute("aria-controls");
    var panel = id ? doc.getElementById(id) : null;
    return splitOf(panel) || splitOf(el);
  }

  function parts(split) {
    var panel = split.querySelector(PANEL);
    return {
      panel: panel,
      edge: panel ? panel.querySelector(EDGE) : null,
      launcher: split.querySelector("[data-pk-side-open]"),
      close: panel ? panel.querySelector("[data-pk-side-close]") : null
    };
  }

  function wide() {
    return !window.matchMedia || window.matchMedia(WIDE).matches;
  }

  function fine() {
    return !window.matchMedia || window.matchMedia("(pointer: fine)").matches;
  }

  function isOpen(split) {
    var side = split.getAttribute("data-pk-side");
    return side === "open" || (side !== "closed" && wide());
  }

  function area(split) {
    var name = split.getAttribute("data-pk-area");
    return name && AREA.test(name) ? name : null;
  }

  /* --- kept state ------------------------------------------------------------------ */

  function readKept(split) {
    var name = area(split);
    if (!name) return null;
    try {
      var kept = JSON.parse(window.localStorage.getItem(STORE + name) || "null");
      return kept && typeof kept === "object" ? kept : null;
    } catch (e) {
      return null;
    }
  }

  function keep(split) {
    var name = area(split);
    if (!name) return;
    var width = split.style.getPropertyValue("--pk-side-w");
    var kept = { closed: split.getAttribute("data-pk-side") === "closed" };
    if (width) kept.width = parseInt(width, 10);
    try {
      window.localStorage.setItem(STORE + name, JSON.stringify(kept));
    } catch (e) {
      /* storage refused (private mode, quota): the state lasts until the page closes */
    }
  }

  /* --- width ----------------------------------------------------------------------- */

  /* The panel is never wider than 60 % of the split (the stylesheet caps it as well); a
   * split that is not laid out yet has no width, then only the edge's bounds count. */
  function bounds(split, edge) {
    var low = edge ? parseInt(edge.getAttribute("aria-valuemin"), 10) : NaN;
    var high = edge ? parseInt(edge.getAttribute("aria-valuemax"), 10) : NaN;
    var room = Math.floor(split.getBoundingClientRect().width * 0.6);
    low = isNaN(low) ? MIN : low;
    high = isNaN(high) ? MAX : high;
    if (room > 0) high = Math.min(high, room);
    return { low: low, high: Math.max(low, high) };
  }

  function drawn(split) {
    var p = parts(split);
    return p.panel ? Math.round(p.panel.getBoundingClientRect().width) : 0;
  }

  /* The width the panel has or is about to have: a width set here counts at once, also
   * while a shortened transition (reduced motion) still draws the one before. */
  function current(split) {
    var set = parseInt(split.style.getPropertyValue("--pk-side-w"), 10);
    if (isNaN(set)) return drawn(split);
    var b = bounds(split, parts(split).edge);
    return Math.min(Math.max(set, b.low), b.high);
  }

  function showValue(split) {
    var edge = parts(split).edge;
    var width = current(split);
    if (edge && width > 0) edge.setAttribute("aria-valuenow", String(width));
  }

  function setWidth(split, width, kept) {
    /* A kept width comes back without the 60 % cap of today's window: the stylesheet
     * caps what is shown, the kept value stays for a wider window. */
    var b = bounds(kept ? UNSIZED : split, parts(split).edge);
    var px = Math.round(Math.min(Math.max(width, b.low), b.high));
    split.style.setProperty("--pk-side-w", px + "px");
    showValue(split);
  }

  function resetWidth(split) {
    split.style.removeProperty("--pk-side-w");
    showValue(split);
  }

  /* --- open and close -------------------------------------------------------------- */

  function announce(split) {
    var detail = { area: area(split), open: isOpen(split), width: current(split) };
    var event;
    try {
      event = new CustomEvent("pk:side-panel", { bubbles: true, detail: detail });
    } catch (e) {
      return;
    }
    split.dispatchEvent(event);
  }

  function setOpen(split, open, moveFocus) {
    var p = parts(split);
    split.setAttribute("data-pk-side", open ? "open" : "closed");
    if (p.launcher) p.launcher.setAttribute("aria-expanded", open ? "true" : "false");
    if (moveFocus) {
      /* With a mouse the field takes the focus; on a touch screen that would open the
       * on-screen keyboard over the panel, so the close button takes it there. */
      var field = fine() && p.panel ? p.panel.querySelector(FIELD) : null;
      var target = open ? field || p.close : p.launcher;
      if (target && target.focus) target.focus();
    }
    showValue(split);
    keep(split);
    announce(split);
  }

  /* --- splits and fields that appear ------------------------------------------------ */

  function fit(field) {
    if (!field || !field.style) return;
    field.style.height = "auto";
    field.style.height = field.scrollHeight + field.offsetHeight - field.clientHeight + "px";
  }

  function setUp(split) {
    if (known) {
      if (known.has(split)) return;
      known.add(split);
    }
    var kept = readKept(split);
    if (kept) {
      if (kept.closed === true) split.setAttribute("data-pk-side", "closed");
      if (typeof kept.width === "number" && isFinite(kept.width)) setWidth(split, kept.width, true);
    }
    showValue(split);
  }

  function scan(node) {
    if (!node || node.nodeType !== 1) return;
    if (node.matches && node.matches(SPLIT)) setUp(node);
    var splits = node.querySelectorAll ? node.querySelectorAll(SPLIT) : [];
    for (var i = 0; i < splits.length; i += 1) setUp(splits[i]);
    if (node.matches && node.matches(FIELD) && node.value) fit(node);
    var fields = node.querySelectorAll ? node.querySelectorAll(FIELD) : [];
    for (var j = 0; j < fields.length; j += 1) if (fields[j].value) fit(fields[j]);
  }

  /* --- events ---------------------------------------------------------------------- */

  doc.addEventListener("click", function (event) {
    var opener = event.target.closest && event.target.closest("[data-pk-side-open]");
    var closer = event.target.closest && event.target.closest("[data-pk-side-close]");
    var control = opener || closer;
    var split = control ? byControl(control) : null;
    if (!split) return;
    event.preventDefault();
    setOpen(split, Boolean(opener), true);
  });

  doc.addEventListener("dblclick", function (event) {
    var edge = event.target.closest && event.target.closest(EDGE);
    var split = splitOf(edge);
    if (!split) return;
    resetWidth(split);
    keep(split);
    announce(split);
  });

  doc.addEventListener("keydown", function (event) {
    var target = event.target;
    var edge = target.closest && target.closest(EDGE);
    if (edge) {
      var split = splitOf(edge);
      if (!split) return;
      var rtl = window.getComputedStyle(split).direction === "rtl";
      var step = event.shiftKey ? BIG_STEP : STEP;
      var b = bounds(split, edge);
      var width = current(split);
      if (event.key === "ArrowLeft") width += rtl ? -step : step;
      else if (event.key === "ArrowRight") width += rtl ? step : -step;
      else if (event.key === "Home") width = b.low;
      else if (event.key === "End") width = b.high;
      else return;
      event.preventDefault();
      setWidth(split, width);
      keep(split);
      announce(split);
      return;
    }
    if (
      event.key === "Enter" &&
      !event.shiftKey &&
      !event.altKey &&
      !event.ctrlKey &&
      !event.metaKey &&
      !event.isComposing &&
      target.matches &&
      target.matches(".pk-composer[data-pk-send-on-enter] textarea")
    ) {
      var form = target.form;
      var send = form ? form.querySelector("[data-pk-composer-send]") : null;
      event.preventDefault();
      if (!send || send.disabled || send.getAttribute("aria-disabled") === "true") return;
      if (form.requestSubmit) form.requestSubmit(send);
      else send.click();
    }
  });

  doc.addEventListener("input", function (event) {
    if (event.target.matches && event.target.matches(FIELD)) fit(event.target);
  });

  /* After sending, the console usually empties the field: fit it once that is drawn. */
  doc.addEventListener("submit", function (event) {
    var field = event.target.querySelector && event.target.querySelector(FIELD);
    if (field && window.requestAnimationFrame) {
      window.requestAnimationFrame(function () {
        fit(field);
      });
    }
  });

  doc.addEventListener("focusin", function (event) {
    var split = event.target.matches && event.target.matches(EDGE) ? splitOf(event.target) : null;
    if (split) showValue(split);
  });

  var drag = null;

  doc.addEventListener("pointerdown", function (event) {
    var edge = event.target.closest && event.target.closest(EDGE);
    var split = splitOf(edge);
    if (!split || event.button !== 0) return;
    event.preventDefault();
    drag = {
      split: split,
      edge: edge,
      id: event.pointerId,
      x: event.clientX,
      width: current(split),
      sign: window.getComputedStyle(split).direction === "rtl" ? -1 : 1
    };
    edge.setAttribute("data-pk-active", "");
    if (edge.setPointerCapture) edge.setPointerCapture(event.pointerId);
    edge.focus();
  });

  doc.addEventListener("pointermove", function (event) {
    if (!drag || event.pointerId !== drag.id) return;
    setWidth(drag.split, drag.width + drag.sign * (drag.x - event.clientX));
  });

  function endDrag(event) {
    if (!drag || event.pointerId !== drag.id) return;
    var split = drag.split;
    drag.edge.removeAttribute("data-pk-active");
    drag = null;
    keep(split);
    announce(split);
  }

  doc.addEventListener("pointerup", endDrag);
  doc.addEventListener("pointercancel", endDrag);

  if (typeof MutationObserver === "function") {
    new MutationObserver(function (records) {
      for (var i = 0; i < records.length; i += 1) {
        for (var j = 0; j < records[i].addedNodes.length; j += 1) scan(records[i].addedNodes[j]);
      }
    }).observe(root, { childList: true, subtree: true });
  }

  function start() {
    root.setAttribute("data-pk-side-panel", "");
    scan(doc.body);
  }

  window.pkSidePanel = {
    open: function (el) {
      var split = splitOf(el) || (el && el.querySelector ? el.querySelector(SPLIT) : null);
      if (split) setOpen(split, true, false);
    },
    close: function (el) {
      var split = splitOf(el) || (el && el.querySelector ? el.querySelector(SPLIT) : null);
      if (split) setOpen(split, false, false);
    },
    fit: fit
  };

  if (doc.readyState === "loading") doc.addEventListener("DOMContentLoaded", start);
  else start();
})();
