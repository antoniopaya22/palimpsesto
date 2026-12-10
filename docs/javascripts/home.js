/* palimpsesto landing page: the ultraviolet lamp, the render comparison, the
   install command. No dependencies. */
(function () {
  "use strict";

  var reduced = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---- Navigation border once the page scrolls ------------------------- */
  var nav = document.getElementById("lp-nav");
  if (nav) {
    var onScroll = function () { nav.classList.toggle("is-scrolled", window.scrollY > 8); };
    window.addEventListener("scroll", onScroll, { passive: true });
    onScroll();
  }

  /* ---- The lamp ---------------------------------------------------------- */
  var lamp = document.getElementById("lamp");
  var stage = document.getElementById("lamp-stage");
  if (lamp && stage) {
    var hint = document.getElementById("lamp-hint");
    if (hint && window.matchMedia("(hover: none)").matches) hint.textContent = hint.dataset.touch;

    var hidden = Array.prototype.slice.call(stage.querySelectorAll(".pg--ink [data-hidden]"));
    var finds = {};
    Array.prototype.forEach.call(document.querySelectorAll(".t-find"), function (el) { finds[el.dataset.find] = el; });

    var radius = function () { return parseFloat(getComputedStyle(stage).getPropertyValue("--lr")) || 92; };
    var pos = { x: 0, y: 0 };

    var place = function (x, y) {
      pos.x = x; pos.y = y;
      stage.style.setProperty("--x", x + "px");
      stage.style.setProperty("--y", y + "px");
      var box = stage.getBoundingClientRect();
      var r = radius() * 0.85;
      hidden.forEach(function (el) {
        var b = el.getBoundingClientRect();
        var left = b.left - box.left, top = b.top - box.top;
        // Distance from the centre of the lamp to the line's box.
        var dx = Math.max(left - x, 0, x - (left + b.width));
        var dy = Math.max(top - y, 0, y - (top + Math.max(b.height, 4)));
        var under = dx * dx + dy * dy < r * r;
        var find = finds[el.dataset.hidden];
        if (find) {
          find.classList.toggle("is-lit", under);
          if (under) find.classList.add("is-seen");
        }
      });
    };

    // Where the hidden lines are, for the lamp to pass over them on its own.
    var targets = function () {
      var box = stage.getBoundingClientRect();
      return hidden.map(function (el) {
        var b = el.getBoundingClientRect();
        return { x: b.left - box.left + Math.min(b.width, box.width * 0.7) / 2, y: b.top - box.top + b.height / 2 };
      });
    };

    var auto = !reduced, idleSince = 0, start = performance.now();
    var sweep = function (now) {
      if (auto) {
        var box = stage.getBoundingClientRect();
        var t = (now - start) / 1000;
        var pts = targets();
        // A slow figure of eight between the two hidden lines.
        var a = pts[0] || { x: box.width / 2, y: box.height / 2 };
        var b = pts[1] || a;
        var phase = (Math.sin(t * 0.55) + 1) / 2;
        var cx = a.x + (b.x - a.x) * phase + Math.sin(t * 1.1) * box.width * 0.22;
        var cy = a.y + (b.y - a.y) * phase + Math.sin(t * 0.8) * 28;
        place(Math.max(20, Math.min(box.width - 20, cx)), Math.max(20, Math.min(box.height - 20, cy)));
      } else if (!reduced && idleSince && performance.now() - idleSince > 4000) {
        auto = true; start = performance.now() - 1000;
      }
      window.requestAnimationFrame(sweep);
    };

    var follow = function (e) {
      var box = stage.getBoundingClientRect();
      auto = false; idleSince = 0;
      lamp.classList.add("is-touched");
      place(e.clientX - box.left, e.clientY - box.top);
    };
    stage.addEventListener("pointermove", follow);
    stage.addEventListener("pointerdown", function (e) { stage.setPointerCapture(e.pointerId); follow(e); });
    stage.addEventListener("pointerleave", function () { idleSince = performance.now(); });
    stage.addEventListener("pointerup", function () { idleSince = performance.now(); });

    if (reduced) {
      var first = targets()[0];
      if (first) place(first.x, first.y);
    } else {
      window.requestAnimationFrame(sweep);
    }
  }

  /* ---- Render comparison ------------------------------------------------- */
  var rd = document.getElementById("rd");
  if (rd) {
    var note = rd.querySelector(".rd__note");
    var tabs = rd.querySelectorAll(".rd__tabs button");
    Array.prototype.forEach.call(tabs, function (tab) {
      tab.addEventListener("click", function () {
        var view = tab.dataset.view;
        rd.dataset.view = view;
        Array.prototype.forEach.call(tabs, function (other) {
          var on = other === tab;
          other.classList.toggle("is-on", on);
          other.setAttribute("aria-selected", on ? "true" : "false");
        });
        if (note) note.textContent = note.dataset[view];
      });
    });
  }

  /* ---- Copy the install command ----------------------------------------- */
  var copy = document.querySelector(".lp-install__copy");
  var cmd = document.getElementById("lp-install-cmd");
  if (copy && cmd && navigator.clipboard) {
    var label = copy.textContent;
    copy.addEventListener("click", function () {
      navigator.clipboard.writeText(cmd.textContent).then(function () {
        copy.textContent = copy.dataset.copied;
        setTimeout(function () { copy.textContent = label; }, 1600);
      });
    });
  }
})();
