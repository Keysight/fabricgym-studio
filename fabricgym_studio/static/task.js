// Task panels (templates/_ui.html task_panel; docs/designs/design-language.md#task-panel,
// ui-refinement.md#tasks). Every panel's bar takes its fraction from data-fraction, as a
// template writes no style. A panel with data-progress-url is live: it is polled (every
// data-poll seconds, default 1) with fetch, not htmx, so a poll never sets a control busy or
// shows the page line, and each progress document (fabricgym_studio/tasks.py task_json) is
// applied in place. The bar, the step line and the output well are never replaced, so the
// bar's animation never restarts and a selection in the output survives; the badge is
// replaced (from the server's badge_html) only when the state or reason changes, so its
// spinner keeps turning. Output is appended as text nodes; a well with data-output-cap (in
// UTF-16 code units, bounded by the server's byte buffer) drops its earliest text past the
// cap, never inside a surrogate pair, and starts with the server's data-output-trimmed line,
// so a tab left open shows what a reload would. Elapsed time ticks every second from
// started_at, on the server's clock. When the task ends, polling stops; a panel with
// data-final-url is swapped once for the server's final panel through htmx, else the end
// state stays in place; with data-final-target (a selector) the server's final markup fills
// that element instead, for a panel inside a partial whose final form is the whole partial.
// A poll answered 404 (or 410, which the studio does not send) finds the task gone: it
// ends in place as lost. A poll answered 409 follows a task another has replaced (a lab's
// newer command): it stops, and the final URL redraws the panel for the task there now
// (tasks.py task_json holds this contract). When the final
// panel cannot be fetched, an ended task keeps the end state the server sent (badge,
// duration, its announcement) and a note says only that its summary did not load; a
// replaced task, which never ended in this panel, ends as lost. A panel with
// data-done-event fires that event on the body, once, when its task ends, is replaced or
// is lost (a lab command's "lab-changed", which refreshes the page's command buttons).
// After the redraw, focus that was in the panel goes to the same control in the new one
// (or its title), and a data-task-announce in the new markup is said politely. A panel's
// start is said once (when it is drawn, or when a task drawn before the page loaded starts
// running) and its end once; a panel drawn beside an alert (a refused run) says nothing,
// as the alert is the news.
// While any live panel runs, the document title leads with it.
// A running panel in a [data-sticky-host] sticks under the top bar (app.css). Stuck there,
// its open output folds to the head, bar and step line, so it covers little of the window;
// the host keeps the folded height as its margin (--stuck-reserve), so the page under it
// never moves, and the output opens again once the host is back in its place; a resize
// while folded measures that height again. Show Output while stuck is the user's call: it
// stays open until the host is next stuck. A Hide or Show the user makes changes the
// panel's height, and the page under it moves with it, as it does when the panel is not
// stuck. An output holding the focus is never folded, which would drop the focus to the page.
(() => {
  const ENDED = new Set(["finished", "failed", "unfinished"]);
  const panels = new WeakMap(); // panel element -> its controller state
  const running = new Set(); // states of panels that are running now
  let baseTitle = null; // the document title before a task led it
  let pageLoaded = false; // false while the page's own panels are found

  // A duration as people say it (design-language.md#words), whole seconds rounded down:
  // tasks.py format_duration is the same rule.
  function formatDuration(seconds) {
    const s = Math.max(0, Math.floor(seconds));
    const pad = (n) => String(n).padStart(2, "0");
    if (s < 60) return `${s} s`;
    if (s < 3600) return `${Math.floor(s / 60)} min ${pad(s % 60)} s`;
    return `${Math.floor(s / 3600)} h ${pad(Math.floor((s % 3600) / 60))} min`;
  }
  // The same wording for a panel another script ticks (app.js, a slow SQL query's).
  window.FabricGymTask = { formatDuration };

  // A start or a success is said politely (#live); a failure assertively (#live-alert,
  // design-language.md#accessibility).
  function announce(text, assertive = false) {
    const live = document.getElementById(assertive ? "live-alert" : "live");
    if (live) live.textContent = text;
  }

  const MAX_BACKOFF = 30000; // a missed poll waits twice as long each time, up to this
  const MISSES_SHOWN = 3; // after this many misses in a row the step line says so

  function badgeWords(s) {
    return s.badgeBox.textContent.replace(/\s+/g, " ").trim();
  }

  function updateTitle() {
    running.forEach((s) => s.panel.isConnected || running.delete(s));
    const first = running.values().next().value;
    if (first) {
      if (baseTitle === null) baseTitle = document.title;
      document.title = `${first.title} running · ${baseTitle}`;
    } else if (baseTitle !== null) {
      document.title = baseTitle;
      baseTitle = null;
    }
  }

  function setRunning(s, on) {
    if (on) running.add(s);
    else running.delete(s);
    updateTitle();
  }

  // The bar: its mode, its progressbar value, and a fraction that never goes backward.
  function applyBar(s, bar) {
    const el = s.bar;
    if (el.dataset.mode !== bar.mode) el.dataset.mode = bar.mode;
    if (bar.value === null || bar.value === undefined) {
      el.removeAttribute("aria-valuenow");
      el.removeAttribute("aria-valuemin");
      el.removeAttribute("aria-valuemax");
    } else {
      el.setAttribute("aria-valuenow", String(bar.value));
      el.setAttribute("aria-valuemin", "0");
      el.setAttribute("aria-valuemax", String(bar.max));
    }
    const fraction = Math.max(s.fraction, Number(bar.fraction) || 0);
    if (fraction !== s.fraction) {
      s.fraction = fraction;
      el.style.setProperty("--task-fraction", String(fraction));
    }
  }

  // Elapsed time, on the server's clock: Date.now() + offset. It is shown whole seconds
  // and never steps back; each tick is timed for the next whole second.
  function tick(s) {
    clearTimeout(s.tickTimer);
    if (!s.panel.isConnected) return forget(s);
    if (s.state !== "running" || s.startedAt === null) return;
    const seconds = (Date.now() + s.offset) / 1000 - s.startedAt;
    s.shown = Math.max(s.shown, Math.floor(seconds));
    const text = formatDuration(s.shown);
    if (s.elapsed.textContent !== text) s.elapsed.textContent = text;
    const toNext = 1000 - ((((seconds * 1000) % 1000) + 1000) % 1000);
    s.tickTimer = setTimeout(() => tick(s), Math.max(20, toNext + 10));
  }

  function atEnd(out) {
    return out.scrollTop + out.clientHeight >= out.scrollHeight - 4;
  }

  function setFollow(s, on) {
    s.follow = on;
    if (s.followBtn) s.followBtn.setAttribute("aria-pressed", String(on));
    if (on && s.output) s.output.scrollTop = s.output.scrollHeight;
  }

  // The well kept to the panel's cap: its earliest text goes, whole text nodes first, and
  // it starts with the trimmed line (the server's words). Text is only removed before what
  // is kept, so a selection there stays where it was.
  function capOutput(s) {
    const out = s.output;
    if (!s.cap || !out || s.outLen <= s.cap) return;
    if (!s.marker) {
      const line = `${s.panel.dataset.outputTrimmed}\n`;
      const first = out.firstChild;
      if (first && first.nodeType === Node.TEXT_NODE && first.data.startsWith(line)) {
        if (first.data.length > line.length) first.splitText(line.length);
        s.marker = first;
      } else {
        s.marker = document.createTextNode(line);
        out.insertBefore(s.marker, first);
        s.outLen += line.length;
      }
    }
    let excess = s.outLen - s.cap;
    let node = s.marker.nextSibling;
    while (excess > 0 && node) {
      const next = node.nextSibling;
      const size = node.textContent.length;
      if (size <= excess) {
        node.remove();
        excess -= size;
        s.outLen -= size;
      } else if (node.nodeType === Node.TEXT_NODE) {
        // Never half a character: a cut just after a high surrogate (0xD800-0xDBFF) takes
        // its low half too. Each node holds whole characters (the server sends them so).
        const last = node.data.charCodeAt(excess - 1);
        const cut = last >= 0xd800 && last <= 0xdbff ? excess + 1 : excess;
        node.deleteData(0, cut);
        s.outLen -= cut;
        excess = 0;
      }
      node = next;
    }
  }

  function apply(s, doc) {
    const panel = s.panel;
    // The server's clock: the least-delayed reading is the closest, so keep the largest.
    if (typeof doc.now === "number") s.offset = Math.max(s.offset, doc.now * 1000 - Date.now());
    if (doc.started_at !== null && doc.started_at !== undefined) s.startedAt = doc.started_at;
    const was = s.state;
    const key = `${doc.state}|${doc.reason || ""}`;
    if (key !== s.badgeKey) {
      const tpl = document.createElement("template");
      tpl.innerHTML = doc.badge_html;
      s.badgeBox.replaceChildren(tpl.content);
      s.badgeKey = key;
    }
    if (doc.state !== was) {
      s.state = doc.state;
      panel.dataset.state = doc.state;
      onScroll(); // a panel that starts running may be stuck already
    }
    applyBar(s, doc.display.bar);
    s.line = doc.display.step_line;
    if (s.step.textContent !== s.line) s.step.textContent = s.line;
    if (doc.output && s.output) {
      if (doc.output.text) {
        s.output.append(document.createTextNode(doc.output.text));
        s.outLen += doc.output.text.length;
        capOutput(s);
        if (s.follow) s.output.scrollTop = s.output.scrollHeight;
      }
      // A render's failure text has no position: the panel keeps none.
      if (doc.output.next !== null && doc.output.next !== undefined) {
        s.position = doc.output.next;
        panel.dataset.position = String(doc.output.next);
      }
    }
    if (doc.state === "running" && was !== "running") {
      setRunning(s, true);
      tick(s);
      if (!s.announcedStart) {
        s.announcedStart = true;
        announce(`${s.title}: ${badgeWords(s)}`);
      }
    }
    if (ENDED.has(doc.state)) {
      clearTimeout(s.tickTimer);
      // An ended panel no longer sticks: its reserve goes (the folded output stays folded
      // until its end opens it), and the scroll anchor keeps the page in view still.
      if (s.folded || s.keptOpen) {
        s.folded = false;
        s.keptOpen = false;
        clearReserve(panel.parentElement);
      }
      if (doc.duration !== null && doc.duration !== undefined) {
        s.elapsed.textContent = formatDuration(doc.duration);
      }
      if (s.when) s.when.textContent = doc.display.when || "";
      const expanded = s.toggle && s.toggle.getAttribute("aria-expanded") === "true";
      if (doc.state === "finished") {
        if (expanded) {
          // Folding the output away with focus in it would drop focus to the page: it
          // goes to the control that opens it again (and the redraw keeps it there).
          const detail = document.getElementById(s.toggle.getAttribute("aria-controls"));
          const focused = detail && detail.contains(document.activeElement);
          toggleDetail(s.toggle);
          if (focused) s.toggle.focus({ preventScroll: true });
        }
      } else {
        // A failure stays open with the output's end in view, whatever Follow says.
        if (s.toggle && !expanded) toggleDetail(s.toggle);
        if (s.output) s.output.scrollTop = s.output.scrollHeight;
      }
    }
  }

  function forget(s) {
    clearTimeout(s.pollTimer);
    clearTimeout(s.tickTimer);
    s.stopped = true;
    setRunning(s, false);
  }

  // The panel's task ended, was replaced or was lost: what else on the page depends on it
  // refreshes, once.
  function done(s) {
    const name = s.panel.dataset.doneEvent;
    if (!name || s.doneFired) return;
    s.doneFired = true;
    document.body.dispatchEvent(new CustomEvent(name, { bubbles: true }));
  }

  async function finish(s, doc) {
    forget(s);
    announce(`${s.title}: ${badgeWords(s)}`, doc.state !== "finished");
    done(s);
    await finalPanel(s);
  }

  // The controls a redraw can put focus back on, by their hook (the copy that has its own
  // text apart from the output's), else by name, else the panel's title.
  const FOCUS_HOOKS = ["data-task-toggle", "data-task-copy", "data-task-wrap", "data-task-follow", "data-task-output"];

  function focusKey(el) {
    return {
      hook: FOCUS_HOOKS.find((h) => el.hasAttribute(h)) || null,
      ownText: el.hasAttribute("data-copy-text"),
      name: el.getAttribute("aria-label"),
    };
  }

  function refocus(panel, key) {
    const shown = (el) => !!el && el.getClientRects().length > 0;
    let el = key.hook
      ? [...panel.querySelectorAll(`[${key.hook}]`)].find((n) => n.hasAttribute("data-copy-text") === key.ownText)
      : null;
    if (!shown(el) && key.name) el = [...panel.querySelectorAll("[aria-label]")].find((n) => n.getAttribute("aria-label") === key.name);
    if (!shown(el)) el = panel.querySelector(".task-title");
    if (el) el.focus({ preventScroll: true });
  }

  // The panel the server draws for the task now, swapped in once (data-final-url).
  async function finalPanel(s) {
    const finalUrl = s.panel.dataset.finalUrl;
    if (!finalUrl) return;
    // An ended task's state here is the server's own: only its summary (a render's reports,
    // a command's next step) is missing, and the note says so, without a second
    // announcement. A replaced task never ended here, so it ends as lost.
    const unavailable = (detail) => {
      if (!s.panel.isConnected) return;
      if (ENDED.has(s.state)) {
        const note = s.panel.querySelector("[data-task-note]");
        if (note) note.hidden = false;
      } else {
        lost(s, `it was replaced, and the task now running could not be loaded${detail}`);
      }
    };
    let html;
    try {
      const response = await fetch(finalUrl, { headers: { Accept: "text/html" }, cache: "no-store" });
      if (!s.panel.isConnected) return;
      if (!response.ok) return unavailable(` (HTTP ${response.status})`);
      html = await response.text();
    } catch (err) {
      return unavailable("");
    }
    if (!s.panel.isConnected) return;
    const active = document.activeElement;
    const key = active && active !== s.panel && s.panel.contains(active) ? focusKey(active) : null;
    const id = s.panel.dataset.taskId;
    const into = s.panel.dataset.finalTarget;
    const target = into ? s.panel.closest(into) : null;
    const host = target || s.panel.parentElement;
    if (target) htmx.swap(target, html, { swapStyle: "innerHTML" });
    else htmx.swap(s.panel, html, { swapStyle: "outerHTML" });
    if (!host) return;
    const fresh = [...host.querySelectorAll(".task-panel")].find((p) => p.dataset.taskId === id)
      || host.querySelector(".task-panel");
    if (key && fresh) refocus(fresh, key);
    const say = host.querySelector("[data-task-announce]");
    if (say) announce(say.dataset.taskAnnounce);
  }

  function schedule(s) {
    if (s.stopped) return;
    const wait = s.misses ? Math.min(s.every * 2 ** s.misses, MAX_BACKOFF) : s.every;
    s.pollTimer = setTimeout(() => poll(s), wait);
  }

  // A poll that got no progress document: the panel keeps what it shows and tries again,
  // later each time; after a few in a row its step line says it is reconnecting.
  function missed(s) {
    s.misses += 1;
    if (s.misses >= MISSES_SHOWN) s.step.textContent = s.step.dataset.reconnecting || s.line;
    schedule(s);
  }

  // The studio no longer has the task (404, 410), or it was replaced and the task now
  // there could not be had (``why``): it ends here, unfinished, with the badge the macro
  // drew for this (template[data-task-lost]), ``why`` as its reason if given, and its bar
  // where it stood: an empty track for a task lost while queued, as it never started.
  function lost(s, why) {
    const tpl = s.panel.querySelector("template[data-task-lost]");
    if (!tpl) return forget(s);
    const reason = tpl.content.querySelector(".badge-reason");
    const now = s.bar.getAttribute("aria-valuenow");
    const bar = s.bar.dataset.mode === "determinate" && now !== null
      ? { mode: "determinate", fraction: s.fraction, value: Number(now), max: Number(s.bar.getAttribute("aria-valuemax")) }
      : { mode: "stopped", fraction: s.state === "queued" ? 0 : 1, value: null, max: null };
    const doc = {
      state: "unfinished", reason: why || (reason ? reason.textContent.trim() : ""), badge_html: tpl.innerHTML,
      duration: s.state === "running" ? s.shown : null, done: true, output: null,
      display: { step_line: s.line, bar, when: "" },
    };
    apply(s, doc);
    const shownReason = s.badgeBox.querySelector(".badge-reason");
    if (why && shownReason) shownReason.textContent = why;
    forget(s);
    announce(`${s.title}: ${badgeWords(s)}`, true);
    done(s);
  }

  // The task the panel follows was replaced by a newer one (409: a lab started another
  // command): polling stops and the final URL redraws the panel for the one there now.
  function superseded(s) {
    forget(s);
    done(s);
    if (s.panel.dataset.finalUrl) finalPanel(s);
    else lost(s);
  }

  async function poll(s) {
    if (s.stopped) return;
    if (!s.panel.isConnected) return forget(s);
    const url = new URL(s.panel.dataset.progressUrl, location.href);
    if (s.position !== null) url.searchParams.set("after", String(s.position));
    let doc;
    try {
      const response = await fetch(url, { headers: { Accept: "application/json" }, cache: "no-store" });
      if (s.stopped || !s.panel.isConnected) return forget(s);
      if (response.status === 404 || response.status === 410) return lost(s);
      if (response.status === 409) return superseded(s);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      doc = await response.json();
    } catch (err) {
      return missed(s);
    }
    if (s.stopped || !s.panel.isConnected) return forget(s);
    s.misses = 0;
    apply(s, doc);
    if (doc.done) finish(s, doc);
    else schedule(s);
  }

  function init(panel) {
    if (panels.has(panel)) return;
    const q = (sel) => panel.querySelector(sel);
    const title = q(".task-title");
    const s = {
      panel,
      title: title ? title.textContent.trim() : "",
      bar: q("[data-task-bar]"),
      step: q("[data-task-step]"),
      badgeBox: q("[data-task-badge]"),
      elapsed: q("[data-task-elapsed]"),
      when: q("[data-task-when]"),
      output: q("[data-task-output]"),
      followBtn: q("[data-task-follow]"),
      toggle: q("[data-task-toggle]"),
      state: panel.dataset.state,
      badgeKey: null,
      fraction: 0,
      offset: Number(panel.dataset.now) * 1000 - Date.now(),
      startedAt: panel.dataset.startedAt ? Number(panel.dataset.startedAt) : null,
      position: panel.dataset.position ? Number(panel.dataset.position) : null,
      cap: Number(panel.dataset.outputCap) || 0,
      outLen: 0,
      marker: null,
      announcedStart: false,
      every: (Number(panel.dataset.poll) || 1) * 1000,
      follow: true,
      shown: 0,
      misses: 0,
      line: "",
      pollTimer: null,
      tickTimer: null,
      stopped: false,
      doneFired: false,
    };
    panels.set(panel, s);
    s.line = s.step.textContent;
    s.badgeKey = `${s.state}|${(q(".badge-reason") || { textContent: "" }).textContent.trim()}`;
    if (s.startedAt !== null) s.shown = Math.floor(Number(panel.dataset.now) - s.startedAt);
    // The first fraction is put in place before the fill's transition is allowed, so a bar
    // drawn part full does not grow from empty.
    const fraction = Number(s.bar.dataset.fraction) || 0;
    s.fraction = fraction;
    s.bar.style.setProperty("--task-fraction", String(fraction));
    void s.bar.offsetWidth; // style the fill at this fraction, then let it ease
    s.bar.setAttribute("data-task-ready", "");
    if (s.output) {
      s.outLen = s.output.textContent.length;
      s.output.scrollTop = s.output.scrollHeight; // the output's end in view
      s.output.addEventListener(
        "scroll",
        (e) => {
          const on = atEnd(e.currentTarget);
          if (on !== s.follow) setFollow(s, on);
        },
        { passive: true },
      );
    }
    // Only a polled panel is live: a panel with nothing to poll (an ended task, a gallery
    // specimen) keeps the time and state it was drawn with, and never leads the title.
    if (ENDED.has(s.state) || !panel.dataset.progressUrl) return;
    if (s.state === "running") {
      setRunning(s, true);
      tick(s);
      onScroll(); // drawn while the page is scrolled past its place: stuck at once
    }
    // The start is said once: here for a panel drawn after the page loaded (a run, a
    // render), unless an alert came with it (a refused run's banner says what happened).
    const alerted = panel.parentElement
      && [...panel.parentElement.children].some((el) => el !== panel && el.matches('[role="alert"]'));
    if (pageLoaded) {
      s.announcedStart = true;
      if (!alerted) announce(`${s.title}: ${badgeWords(s)}`);
    }
    schedule(s);
  }

  function toggleDetail(btn) {
    const detail = document.getElementById(btn.getAttribute("aria-controls"));
    if (!detail) return;
    const open = btn.getAttribute("aria-expanded") !== "true";
    const s = panels.get(btn.closest(".task-panel"));
    const host = s && s.panel.parentElement;
    detail.hidden = !open;
    btn.setAttribute("aria-expanded", String(open));
    const label = btn.querySelector(".btn-label");
    if (label) label.textContent = open ? btn.dataset.hideLabel : btn.dataset.showLabel;
    // Opened while stuck, by any route (Show Output after the script's fold, or after a
    // Hide made before the host stuck): it stays open until the host is next stuck. Opened
    // from the script's fold (the user, or a failure's own end), the output takes back the
    // place its reserve held, so nothing under the host moves.
    if (open && s && host) {
      s.keptOpen = s.keptOpen || isStuck(host);
      if (s.folded) {
        s.folded = false;
        clearReserve(host);
      }
    }
    if (open && s && s.follow && s.output) s.output.scrollTop = s.output.scrollHeight;
  }

  // Stuck under the top bar: the host is sticky (its panel runs) and sits at the bar.
  function isStuck(host) {
    if (getComputedStyle(host).position !== "sticky" || window.scrollY <= 0) return false;
    const bar = parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--topbar")) || 0;
    return host.getBoundingClientRect().top <= bar + 0.5;
  }

  function clearReserve(host) {
    host.removeAttribute("data-stuck");
    host.style.removeProperty("--stuck-reserve");
  }

  function stick(host, s) {
    if (s.folded || s.keptOpen || !s.toggle || s.toggle.getAttribute("aria-expanded") !== "true") return;
    const detail = document.getElementById(s.toggle.getAttribute("aria-controls"));
    if (!detail || detail.contains(document.activeElement)) return;
    toggleDetail(s.toggle);
    s.folded = true;
    setReserve(host, detail);
    host.toggleAttribute("data-stuck", true);
  }

  // The host's bottom margin and the next block's top one collapse into the larger: the
  // reserve is that block's own gap plus the height the folded output gave up, measured
  // open and folded in one go (no paint between, so nothing shows).
  function setReserve(host, detail) {
    detail.hidden = false;
    const open = host.getBoundingClientRect().height;
    detail.hidden = true;
    const folded = host.getBoundingClientRect().height;
    const next = host.nextElementSibling;
    const gap = next ? parseFloat(getComputedStyle(next).marginTop) || 0 : 0;
    host.style.setProperty("--stuck-reserve", `${gap + open - folded}px`);
  }

  function unstick(host, s) {
    s.keptOpen = false;
    if (!s.folded) return clearReserve(host);
    s.folded = false;
    clearReserve(host);
    // Back in its place while it still runs: the output it had open opens again. An ended
    // panel keeps the output its end gave it (a finished one folds it, a failed one opens it).
    if (s.state === "running" && s.toggle && s.toggle.getAttribute("aria-expanded") !== "true") {
      toggleDetail(s.toggle);
    }
  }

  function watchSticky(resized) {
    document.querySelectorAll("[data-sticky-host]").forEach((host) => {
      const panel = host.querySelector(":scope > .task-panel");
      const s = panel && panels.get(panel);
      if (!s) return;
      if (isStuck(host)) {
        if (resized && s.folded) {
          const detail = document.getElementById(s.toggle.getAttribute("aria-controls"));
          if (detail) setReserve(host, detail);
        }
        stick(host, s);
      } else if (s.folded || s.keptOpen || host.hasAttribute("data-stuck")) unstick(host, s);
    });
  }

  let stickyFrame = 0;
  let stickyResized = false;
  const onScroll = (e) => {
    if (e && e.type === "resize") stickyResized = true;
    if (stickyFrame) return;
    stickyFrame = requestAnimationFrame(() => {
      const resized = stickyResized;
      stickyFrame = 0;
      stickyResized = false;
      watchSticky(resized);
    });
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll, { passive: true });

  // The panel's controls: show or hide the output, and the well's Copy, Wrap and Follow.
  document.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-task-toggle], [data-task-copy], [data-task-wrap], [data-task-follow]");
    if (!btn) return;
    const panel = btn.closest(".task-panel");
    const s = panel && panels.get(panel);
    if (btn.matches("[data-task-toggle]")) return toggleDetail(btn);
    const well = btn.closest(".well");
    if (btn.matches("[data-task-wrap]")) {
      const on = btn.getAttribute("aria-pressed") !== "true";
      btn.setAttribute("aria-pressed", String(on));
      if (well) well.classList.toggle("well-wrap", on);
    } else if (btn.matches("[data-task-follow]")) {
      if (s) setFollow(s, btn.getAttribute("aria-pressed") !== "true");
    } else if (btn.matches("[data-task-copy]")) {
      // A button with its own text (Copy Command) copies that; else the output so far.
      const out = well && well.querySelector("[data-task-output]");
      const own = btn.dataset.copyText !== undefined;
      const text = own ? btn.dataset.copyText : out ? out.textContent : null;
      if (text === null) return;
      const flash = (hook) => {
        const note = well && well.querySelector(hook);
        if (!note) return;
        const other = well.querySelector(hook === "[data-task-copied]" ? "[data-task-copy-failed]" : "[data-task-copied]");
        if (other) other.hidden = true;
        note.hidden = false;
        clearTimeout(note.hideTimer);
        note.hideTimer = setTimeout(() => { note.hidden = true; }, 2000);
      };
      // Without the clipboard API (a page not served over https or localhost), the text is
      // selected and copied the old way; if that fails too, the note says Copy can't work.
      const fallback = () => {
        const source = own ? well && well.querySelector(".well-command") : out;
        let ok = false;
        if (source) {
          const range = document.createRange();
          range.selectNodeContents(source);
          const sel = window.getSelection();
          sel.removeAllRanges();
          sel.addRange(range);
          try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
        }
        flash(ok ? "[data-task-copied]" : "[data-task-copy-failed]");
      };
      if (!navigator.clipboard) return fallback();
      navigator.clipboard.writeText(text).then(() => flash("[data-task-copied]"), fallback);
    }
  });

  htmx.onLoad((elt) => {
    if (elt.matches && elt.matches(".task-panel")) init(elt);
    if (elt.querySelectorAll) elt.querySelectorAll(".task-panel").forEach(init);
    if (elt === document.body) pageLoaded = true;
  });
})();
