// Kavach documentation: menu, "on this page", scroll reveals, counters, copy buttons, scene replay.
(() => {
  const reduce = matchMedia("(prefers-reduced-motion: reduce)").matches;

  // Menu on small screens.
  const side = document.getElementById("side");
  const menu = document.querySelector(".menu");
  const scrim = document.querySelector(".scrim");
  const setMenu = (open) => {
    side.classList.toggle("open", open);
    menu.setAttribute("aria-expanded", String(open));
    scrim.hidden = !open;
  };
  menu.addEventListener("click", () => setMenu(!side.classList.contains("open")));
  scrim.addEventListener("click", () => setMenu(false));
  addEventListener("keydown", (e) => { if (e.key === "Escape") setMenu(false); });
  side.querySelector(".active")?.scrollIntoView({ block: "center" });

  // "On this page", from the article's level-2 headings, with a scroll spy.
  const heads = [...document.querySelectorAll(".doc h2[id]")];
  const toc = document.querySelector(".toc");
  if (heads.length > 2) {
    toc.innerHTML = "<b>On this page</b>" + heads.map((h) =>
      `<a href="#${h.id}">${h.textContent}</a>`).join("");
    const links = [...toc.querySelectorAll("a")];
    const spy = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (en.isIntersecting) {
          links.forEach((a) => a.classList.toggle("on", a.getAttribute("href") === "#" + en.target.id));
        }
      });
    }, { rootMargin: "0px 0px -70% 0px" });
    heads.forEach((h) => spy.observe(h));
  }

  // Counters: <span data-count="1935" data-format="in">. Indian digit grouping when asked.
  const fmt = (n, el) => {
    const d = +(el.dataset.decimals || 0);
    if (el.dataset.format === "in") return Math.round(n).toLocaleString("en-IN");
    return n.toFixed(d);
  };
  const count = (el) => {
    const to = +el.dataset.count;
    if (reduce) { el.textContent = fmt(to, el); return; }
    const t0 = performance.now(), dur = 1400;
    const step = (t) => {
      const k = Math.min(1, (t - t0) / dur);
      el.textContent = fmt(to * (1 - Math.pow(1 - k, 3)), el);
      if (k < 1) requestAnimationFrame(step);
    };
    requestAnimationFrame(step);
  };

  // Reveal blocks as they scroll in; start counters and bars at the same moment.
  const targets = document.querySelectorAll(".doc > *, .reveal, .bar, [data-count]");
  document.querySelectorAll(".doc > *:not(.hero)").forEach((el) => el.classList.add("reveal"));
  const io = new IntersectionObserver((entries) => {
    entries.forEach((en) => {
      if (!en.isIntersecting) return;
      const el = en.target;
      el.classList.add("in");
      if (el.dataset.count) count(el);
      el.querySelectorAll?.("[data-count]").forEach((c) => { if (!c.dataset.done) { c.dataset.done = 1; count(c); } });
      io.unobserve(el);
    });
  }, { rootMargin: "0px 0px -8% 0px", threshold: 0.05 });
  targets.forEach((el) => io.observe(el));

  // Copy buttons on code blocks.
  document.querySelectorAll(".code").forEach((box) => {
    const b = document.createElement("button");
    b.className = "copy"; b.type = "button"; b.textContent = "Copy";
    b.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(box.querySelector("code").innerText);
        b.textContent = "Copied";
      } catch { b.textContent = "Select and copy"; }
      setTimeout(() => (b.textContent = "Copy"), 1600);
    });
    box.appendChild(b);
  });

  // Animated scenes: load when near the screen, replay on demand.
  document.querySelectorAll(".embed[data-scene]").forEach((box) => {
    const frame = box.querySelector("iframe");
    const load = () => { frame.src = `${box.dataset.base}scenes/index.html?r=${Date.now()}#${box.dataset.scene}`; };
    new IntersectionObserver((en, obs) => {
      if (en[0].isIntersecting) { load(); obs.disconnect(); }
    }, { rootMargin: "200px" }).observe(box);
    box.querySelector(".replay")?.addEventListener("click", load);
  });
})();
