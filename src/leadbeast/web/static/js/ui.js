// LeadBeast UI glue — tabs, toggles, copy-to-clipboard, outcome chips.
// No framework. Attach-on-load; idempotent.

(function () {
  "use strict";

  function qsa(sel, root) { return Array.from((root || document).querySelectorAll(sel)); }

  // --- Tabs: data-tabs="groupName" on container; data-tab="key" on buttons; data-panel="key" on panels ---
  function wireTabs(root) {
    qsa("[data-tabs]", root).forEach(function (group) {
      var groupName = group.getAttribute("data-tabs");
      var buttons = qsa('[data-tab-group="' + groupName + '"][data-tab]');
      var panels = qsa('[data-tab-group="' + groupName + '"][data-panel]');
      if (!buttons.length) return;
      function activate(key) {
        buttons.forEach(function (b) {
          var on = b.getAttribute("data-tab") === key;
          b.classList.toggle("is-active", on);
          b.setAttribute("aria-selected", on ? "true" : "false");
        });
        panels.forEach(function (p) {
          p.hidden = p.getAttribute("data-panel") !== key;
        });
      }
      buttons.forEach(function (b) {
        b.addEventListener("click", function (e) {
          e.preventDefault();
          activate(b.getAttribute("data-tab"));
        });
      });
      // Initial state: respect any already-active button, else first button.
      var active = buttons.find(function (b) { return b.classList.contains("is-active"); }) || buttons[0];
      activate(active.getAttribute("data-tab"));
    });
  }

  // --- Expand/collapse: [data-toggle-target="#id"] flips hidden on target ---
  function wireToggles(root) {
    qsa("[data-toggle-target]", root).forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.preventDefault();
        var sel = btn.getAttribute("data-toggle-target");
        var target = document.querySelector(sel);
        if (!target) return;
        var wasHidden = target.hidden;
        target.hidden = !wasHidden;
        btn.classList.toggle("is-active", wasHidden);
        var openLabel = btn.getAttribute("data-open-label");
        var closeLabel = btn.getAttribute("data-close-label");
        if (openLabel && closeLabel) btn.textContent = wasHidden ? closeLabel : openLabel;
      });
    });
  }

  // --- Copy to clipboard ---
  function wireCopy(root) {
    qsa("[data-copy]", root).forEach(function (btn) {
      btn.addEventListener("click", function (e) {
        e.preventDefault();
        var text = btn.getAttribute("data-copy");
        if (!text) {
          var sel = btn.getAttribute("data-copy-source");
          if (sel) {
            var node = document.querySelector(sel);
            if (node) text = node.innerText || node.textContent || "";
          }
        }
        if (!text) return;
        var done = function () {
          var original = btn.getAttribute("data-copy-label") || btn.textContent;
          btn.setAttribute("data-copy-label", original);
          btn.textContent = "Copied";
          setTimeout(function () { btn.textContent = original; }, 1500);
        };
        if (navigator.clipboard) navigator.clipboard.writeText(text).then(done, done);
        else done();
      });
    });
  }

  // --- Outcome chips: visual highlight when picked (actual submission is HTMX / form) ---
  function wireOutcomeChips(root) {
    qsa("[data-outcome-group]", root).forEach(function (group) {
      var chips = qsa("[data-outcome-value]", group);
      chips.forEach(function (chip) {
        chip.addEventListener("click", function () {
          chips.forEach(function (c) { c.classList.remove("is-active"); });
          chip.classList.add("is-active");
        });
      });
    });
  }

  function init(root) {
    wireTabs(root);
    wireToggles(root);
    wireCopy(root);
    wireOutcomeChips(root);
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", function () { init(document); });
  } else {
    init(document);
  }

  // Re-wire after HTMX swaps a fragment in.
  document.body.addEventListener("htmx:afterSwap", function (e) {
    init(e.detail.target);
  });
})();
