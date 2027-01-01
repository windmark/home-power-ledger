/* The page of Home Power Ledger. Plain JavaScript, so that nothing has to be built. */

const DOMAIN = "home_power_ledger";
const MINUTE = 60;
const DAY = 86400;
const LIVE_EVERY = 5000;
// Somebody can press the button after the device was switched on.
const LIVE_BEFORE = 3 * MINUTE;

const ICONS = {
  menu: "M3,6H21V8H3V6M3,11H21V13H3V11M3,16H21V18H3V16Z",
  back: "M20,11V13H8L13.5,18.5L12.08,19.92L4.16,12L12.08,4.08L13.5,5.5L8,11H20Z",
  check: "M21,7L9,19L3.5,13.5L4.91,12.09L9,16.17L19.59,5.59L21,7Z",
  close:
    "M19,6.41L17.59,5L12,10.59L6.41,5L5,6.41L10.59,12L5,17.59L6.41,19L12,13.41L17.59,19L19,17.59L13.41,12L19,6.41Z",
  clock:
    "M12,20A8,8 0 0,0 20,12A8,8 0 0,0 12,4A8,8 0 0,0 4,12A8,8 0 0,0 12,20M12,2A10,10 0 0,1 22,12A10,10 0 0,1 12,22A10,10 0 0,1 2,12A10,10 0 0,1 12,2M12.5,7V12.25L17,14.92L16.25,16.15L11,13V7H12.5Z",
  search:
    "M9.5,3A6.5,6.5 0 0,1 16,9.5C16,11.11 15.41,12.59 14.44,13.73L14.71,14H15.5L20.5,19L19,20.5L14,15.5V14.71L13.73,14.44C12.59,15.41 11.11,16 9.5,16A6.5,6.5 0 0,1 3,9.5A6.5,6.5 0 0,1 9.5,3M9.5,5C7,5 5,7 5,9.5C5,12 7,14 9.5,14C12,14 14,12 14,9.5C14,7 12,5 9.5,5Z",
  help: "M10,19H13V22H10V19M12,2C17.35,2.22 19.68,7.62 16.5,11.67C15.67,12.67 14.33,13.33 13.67,14.17C13,15 13,16 13,17H10C10,15.33 10,13.92 10.67,12.92C11.33,11.92 12.67,11.33 13.5,10.67C15.92,8.43 15.32,5.26 12,5A3,3 0 0,0 9,8H6A6,6 0 0,1 12,2Z",
  play: "M8,5.14V19.14L19,12.14L8,5.14Z",
  next: "M8.59,16.58L13.17,12L8.59,7.41L10,6L16,12L10,18L8.59,16.58Z",
  plus: "M19,13H13V19H11V13H5V11H11V5H13V11H19V13Z",
};

const STYLE = `
:host { display: block; min-height: 100vh; background: var(--primary-background-color, #fafafa);
  color: var(--primary-text-color, #212121); font-family: var(--ha-font-family-body, Roboto, sans-serif);
  --accent: var(--primary-color, #03a9f4); --muted: var(--secondary-text-color, #727272);
  --line: var(--divider-color, rgba(0,0,0,.12)); }
* { box-sizing: border-box; }
[hidden] { display: none !important; }
header > [hidden] + span { padding-left: 8px; }
header { display: flex; align-items: center; gap: 8px; height: 56px; padding: 0 8px; position: sticky; top: 0;
  z-index: 1; background: var(--app-header-background-color, var(--primary-color, #03a9f4));
  color: var(--app-header-text-color, #fff); font-size: 20px; }
main { max-width: 560px; margin: 0 auto; padding: 16px 16px 48px; }
h1 { font-size: 24px; font-weight: 500; line-height: 1.3; margin: 8px 0 6px; outline: none; }
h2 { font-size: 16px; font-weight: 500; margin: 24px 0 8px; }
p { font-size: 16px; line-height: 1.5; margin: 0 0 12px; }
.muted { color: var(--muted); font-size: 14px; }
.card { background: var(--ha-card-background, var(--card-background-color, #fff)); border-radius: 12px;
  border: 1px solid var(--line); padding: 16px; margin: 12px 0; }
button { font: inherit; color: inherit; background: none; border: 0; cursor: pointer; text-align: left; }
button:focus-visible, input:focus-visible, g:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
button[disabled] { opacity: .5; cursor: default; }
.icon { display: grid; place-items: center; width: 44px; height: 44px; border-radius: 50%; }
.wide { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 52px; padding: 0 16px;
  margin-top: 8px; border: 1px solid var(--line); border-radius: 12px; font-size: 16px;
  background: var(--ha-card-background, var(--card-background-color, #fff)); }
.main { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
.row { display: flex; align-items: center; gap: 12px; width: 100%; min-height: 56px; padding: 8px 0;
  border-top: 1px solid var(--line); font-size: 16px; }
.row:first-child { border-top: 0; }
.row span:last-of-type { margin-left: auto; text-align: right; }
.chips { display: flex; flex-wrap: wrap; gap: 8px; }
.chip { min-height: 44px; padding: 0 16px; border-radius: 22px; border: 1px solid var(--line); font-size: 15px;
  display: inline-flex; align-items: center; gap: 6px; }
.chip[aria-pressed="true"] { background: var(--accent); border-color: var(--accent); color: var(--text-primary-color, #fff); }
form { display: flex; gap: 8px; margin-top: 12px; }
input { flex: 1; min-width: 0; height: 48px; padding: 0 12px; font: inherit; font-size: 16px; color: inherit;
  background: none; border: 1px solid var(--line); border-radius: 12px; }
svg { display: block; fill: currentColor; flex: none; }
.graph { width: 100%; height: auto; margin: 4px 0; }
.graph text { fill: var(--muted); font-size: 12px; }
.graph .grid { stroke: var(--line); stroke-width: 1; }
.graph .power { fill: none; stroke: var(--accent); stroke-width: 2; stroke-linejoin: round; }
.graph .behind { stroke: var(--muted); stroke-width: 1.5; }
.graph .own { fill: var(--accent); opacity: .85; }
.legend { display: flex; flex-wrap: wrap; gap: 4px 16px; margin: 4px 0 0; }
.legend span { display: inline-flex; align-items: center; gap: 6px; }
.legend i { width: 14px; height: 12px; border-radius: 2px; background: var(--accent); opacity: .85; }
.legend i.line { height: 2px; background: var(--muted); opacity: 1; }
.graph .use { cursor: pointer; }
.graph .use .mark { fill: var(--accent); opacity: .5; }
.graph .use[aria-pressed="true"] .mark { opacity: 1; }
.selected { font-weight: 500; margin: 12px 0 0; }
.error { color: var(--error-color, #db4437); }
.wide + .muted, div + .muted { margin-top: 12px; }
.card > .muted:last-child { margin: 8px 0 0; }
.live { margin-bottom: 16px; }
.waiting { min-height: 130px; display: grid; place-items: center; }
`;

const SVG = "http://www.w3.org/2000/svg";

function add(node, props, children) {
  for (const [key, value] of Object.entries(props || {})) {
    if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== undefined && value !== null && value !== false)
      node.setAttribute(key, value === true ? "" : value);
  }
  // Text is never read as HTML, as names come from people.
  node.append(...children.flat().filter((c) => c !== null && c !== undefined));
  return node;
}
const h = (tag, props, ...children) =>
  add(document.createElement(tag), props, children);
const s = (tag, props, ...children) =>
  add(document.createElementNS(SVG, tag), props, children);
const icon = (name, size = 24) =>
  s(
    "svg",
    { viewBox: "0 0 24 24", width: size, height: size, "aria-hidden": "true" },
    s("path", { d: ICONS[name] }),
  );

const lower = (name) =>
  // Only what is written like a normal word. "PS5" stays as it is.
  /^[A-Z][a-z ]+$/.test(name) ? name[0].toLowerCase() + name.slice(1) : name;

function lasts(seconds) {
  if (seconds < 100) return `${Math.round(seconds)} seconds`;
  const minutes = Math.round(seconds / MINUTE);
  if (minutes < 60) return `${minutes} minutes`;
  const rest = minutes % 60;
  return `${Math.floor(minutes / 60)} h${rest ? ` ${rest} min` : ""}`;
}

class PowerLedgerPanel extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._screen = "loading";
    this._drawn = 0;
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (first) this._start();
  }

  set narrow(narrow) {
    this._narrow = narrow;
    this._menu?.toggleAttribute("hidden", !narrow);
  }

  connectedCallback() {
    if (this._hass && this._screen === "live") this._poll();
  }

  disconnectedCallback() {
    clearTimeout(this._timer);
  }

  _call(command, data = {}) {
    return this._hass.callWS({ type: `${DOMAIN}/${command}`, ...data });
  }

  async _start() {
    this._show("loading");
    try {
      this._data = await this._call("overview", { refresh: true });
    } catch (error) {
      this._show("failed");
      return;
    }
    if (!this._data.ready) {
      // The first time, two weeks are read.
      this._show("reading");
      this._timer = setTimeout(() => this._start(), LIVE_EVERY);
      return;
    }
    this._total = this._asked().length;
    this._show(this._data.devices.length ? "overview" : "own");
  }

  _asked() {
    // First what is not known at all, then what uses the most.
    return this._data.devices
      .filter((d) => d.question)
      .sort(
        (a, b) =>
          Boolean(a.found) - Boolean(b.found) ||
          b.question.kwh_per_day - a.question.kwh_per_day,
      );
  }

  // ---- Times, in the time zone of the home

  _format(time, options) {
    const locale = this._hass.locale || {};
    const twelve = { 12: true, 24: false }[locale.time_format];
    return new Intl.DateTimeFormat(locale.language || "en", {
      timeZone: this._hass.config?.time_zone,
      ...(options.hour && twelve !== undefined ? { hour12: twelve } : {}),
      ...options,
    }).format(new Date(time * 1000));
  }

  _time(time) {
    return this._format(time, { hour: "2-digit", minute: "2-digit" });
  }

  _date(time) {
    // Sortable, so that days can be compared.
    return new Intl.DateTimeFormat("sv-SE", {
      timeZone: this._hass.config?.time_zone,
    }).format(new Date(time * 1000));
  }

  _day(time, short) {
    const now = Date.now() / 1000;
    const date = this._date(time);
    if (date === this._date(now)) return "Today";
    if (date === this._date(now - DAY)) return "Yesterday";
    if (!short)
      return this._format(time, {
        weekday: "long",
        day: "numeric",
        month: "long",
      });
    const weekday = this._format(time, { weekday: "short" });
    return `${weekday} ${this._format(time, { day: "numeric" })}`;
  }

  _hour(time) {
    const [hour, minute] = new Intl.DateTimeFormat("en-GB", {
      timeZone: this._hass.config?.time_zone,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .format(new Date(time * 1000))
      .split(":");
    return Number(hour) + Number(minute) / 60;
  }

  // ---- The frame

  _show(screen, data) {
    clearTimeout(this._timer);
    this._screen = screen;
    this._drawn += 1;
    const back = { live: 1, detail: 1, question: 1, own: 1 }[screen];
    const canGoBack = back && this._data?.devices.length;
    this._menu = canGoBack
      ? null
      : h(
          "button",
          {
            class: "icon",
            "aria-label": "Menu",
            hidden: !this._narrow,
            onclick: () =>
              this.dispatchEvent(
                new CustomEvent("hass-toggle-menu", {
                  bubbles: true,
                  composed: true,
                }),
              ),
          },
          icon("menu"),
        );
    const main = h("main", {}, this[`_${screen}`](data));
    this.shadowRoot.replaceChildren(
      h("style", {}, STYLE),
      h(
        "header",
        {},
        this._menu ||
          h(
            "button",
            {
              class: "icon",
              "aria-label": "Back",
              onclick: () => this._show("overview"),
            },
            icon("back"),
          ),
        h("span", {}, "Power Ledger"),
      ),
      main,
    );
    window.scrollTo?.(0, 0);
    this.scrollIntoView?.({ block: "start" });
    main.querySelector("h1")?.focus({ preventScroll: true });
  }

  _title(text) {
    return h("h1", { tabindex: "-1" }, text);
  }

  async _do(button, command, data, then) {
    const buttons = this.shadowRoot.querySelectorAll("main button");
    buttons.forEach((b) => (b.disabled = true));
    try {
      this._data = await this._call(command, data);
    } catch (error) {
      buttons.forEach((b) => (b.disabled = false));
      const text = "That did not work. Please try again.";
      const known = this.shadowRoot.querySelector(".failed");
      if (!known)
        button.after(h("p", { class: "error failed", role: "alert" }, text));
      return;
    }
    then();
  }

  _loading() {
    return [h("div", { class: "waiting muted" }, "Loading …")];
  }

  _reading() {
    return [
      this._title("Reading the last two weeks"),
      h("p", {}, "This takes a minute or two, and only the first time."),
    ];
  }

  _failed() {
    return [
      this._title("Home Power Ledger is not ready"),
      h(
        "p",
        {},
        "It is still starting, or it has no sensor for the power of the house.",
      ),
      h("button", { class: "wide", onclick: () => this._start() }, "Try again"),
    ];
  }

  // ---- What do you have at home?

  _own() {
    const before = this._data.devices.map((d) => d.name);
    const chosen = new Set(before);
    const names = [...new Set([...this._data.kinds, ...before])];
    const chips = h("div", { class: "chips" });
    const chip = (name) =>
      h(
        "button",
        {
          class: "chip",
          "aria-pressed": String(chosen.has(name)),
          onclick: (event) => {
            const on = !chosen.has(name);
            if (on) chosen.add(name);
            else chosen.delete(name);
            event.currentTarget.setAttribute("aria-pressed", String(on));
            forgotten();
          },
        },
        name,
      );
    chips.append(...names.map(chip));
    const warning = h("p", { class: "muted", "aria-live": "polite" });
    const learned = new Set(
      this._data.devices.filter((d) => d.found).map((d) => d.name),
    );
    const forgotten = () => {
      const lost = [...learned].filter((name) => !chosen.has(name));
      warning.textContent = lost.length
        ? `What was learned about ${lost
            .map(lower)
            .join(" and ")} will be forgotten.`
        : "";
    };
    const input = h("input", {
      type: "text",
      maxlength: "60",
      "aria-label": "Another device",
      placeholder: "Another device",
      autocomplete: "off",
    });
    const take = () => {
      const name = input.value.trim();
      input.value = "";
      if (!name) return;
      const same = names.find((n) => n.toLowerCase() === name.toLowerCase());
      if (same) {
        chosen.add(same);
        chips.children[names.indexOf(same)].setAttribute(
          "aria-pressed",
          "true",
        );
      } else {
        names.push(name);
        chosen.add(name);
        chips.append(chip(name));
      }
      forgotten();
    };
    return [
      this._title("What do you have at home?"),
      h(
        "p",
        { class: "muted" },
        "Tap what you own. Devices with a smart plug are measured already, so they are not here.",
      ),
      chips,
      h(
        "form",
        {
          onsubmit: (event) => {
            event.preventDefault();
            take();
          },
        },
        input,
        h("button", { class: "chip", type: "submit" }, icon("plus", 20), "Add"),
      ),
      warning,
      h(
        "button",
        {
          class: "wide main",
          onclick: (event) => {
            take();
            this._do(
              event.currentTarget,
              "own",
              { names: names.filter((n) => chosen.has(n)) },
              () => {
                this._total = this._asked().length;
                this._next();
              },
            );
          },
        },
        "Continue",
      ),
    ];
  }

  // ---- One question for each device

  _next() {
    this._show(this._asked().length ? "question" : "overview");
  }

  _question() {
    const device = this._asked()[0];
    const { question, name } = device;
    const left = this._asked().length;
    this._total = Math.max(this._total || 0, left);
    const answer = (value) => (event) =>
      this._do(
        event.currentTarget,
        "answer",
        { name, start: question.start, answer: value },
        () => this._next(),
      );
    const choice = (value, picture, text) =>
      h(
        "button",
        { class: "wide", onclick: answer(value) },
        icon(picture),
        text,
      );
    const again = device.found && device.listed;
    return [
      h(
        "p",
        { class: "muted" },
        left === 1 ? "Last question" : `${left} questions left`,
      ),
      this._title(
        again
          ? `Is this your ${lower(name)} too?`
          : `Is this your ${lower(name)}?`,
      ),
      h("p", {}, question.habit),
      this._times(question.uses),
      choice("yes", "check", `Yes, that is the ${lower(name)}`),
      choice("no", "close", "No, something else"),
      choice("later", "clock", "Not sure, ask me later"),
    ];
  }

  // ---- The last times, and the power of one of them

  _times(uses, picked) {
    if (!uses.length)
      return h(
        "p",
        { class: "muted" },
        "It did not run in the last two weeks.",
      );
    const now = Date.now() / 1000;
    const recent = uses.filter(({ start }) => start > now - 7 * DAY);
    let days = [];
    if (recent.length >= 3) {
      for (let i = 0; i < 7; i += 1) days.push(now - i * DAY);
    } else {
      // Rarely used: only the days on which it ran, or there is little to see.
      const starts = uses.map(({ start }) => start).reverse();
      days = starts
        .filter(
          (start, i) => !i || this._date(start) !== this._date(starts[i - 1]),
        )
        .slice(0, 7);
    }
    const dates = days.map((d) => this._date(d));
    const shown = uses.filter(({ start }) => dates.includes(this._date(start)));
    const early = shown.some(({ start }) => this._hour(start) < 5);
    const from = early ? 0 : 5;
    const hours = [];
    for (let hour = early ? 0 : 6; hour <= 24; hour += 6) hours.push(hour);
    const left = 84;
    const width = 340;
    const high = 26;
    const x = (hour) =>
      left + ((hour - from) / (24 - from)) * (width - left - 8);
    const bottom = days.length * high + 4;

    const box = h("div", { class: "card" });
    const selected = h("p", { class: "selected", "aria-live": "polite" });
    const curve = h("div", {});
    const marks = [];
    const pick = (use, mark) => {
      marks.forEach((m) => m.setAttribute("aria-pressed", String(m === mark)));
      const { start, seconds } = use;
      selected.textContent = `${this._day(start)}, ${this._time(
        start,
      )}, ${lasts(seconds)}`;
      this._load(curve, use);
      picked?.(use);
    };
    const graph = s(
      "svg",
      {
        class: "graph",
        viewBox: `0 0 ${width} ${bottom + 22}`,
        role: "group",
        "aria-label": "The last uses, one row for each day",
      },
      hours
        .map((hour) => [
          s("line", {
            class: "grid",
            x1: x(hour),
            x2: x(hour),
            y1: 2,
            y2: bottom,
          }),
          s(
            "text",
            {
              x: hour === 24 ? width : x(hour),
              y: bottom + 16,
              "text-anchor":
                hour === 24 ? "end" : hour === 0 ? "start" : "middle",
            },
            `${hour}:00`,
          ),
        ])
        .flat(),
      days.map((day, i) =>
        s("text", { x: 0, y: i * high + 20 }, this._day(day, true)),
      ),
    );
    for (const use of shown) {
      const { start, seconds } = use;
      const y = dates.indexOf(this._date(start)) * high + 16;
      const begin = x(this._hour(start));
      // A long use is a bar. It must not leave the day.
      const long = Math.min(
        (seconds / 3600 / (24 - from)) * (width - left - 8),
        width - begin,
      );
      const size = Math.max(11, long);
      const mark = s(
        "g",
        {
          class: "use",
          role: "button",
          tabindex: "0",
          "aria-label": `${this._day(start)}, ${this._time(start)}, ${lasts(
            seconds,
          )}`,
          onclick: () => pick(use, mark),
          onkeydown: (event) => {
            if (event.key !== "Enter" && event.key !== " ") return;
            event.preventDefault();
            pick(use, mark);
          },
        },
        s("rect", {
          x: begin - 7,
          y: y - 13,
          width: size + 14,
          height: high,
          fill: "transparent",
        }),
        s("rect", {
          class: "mark",
          x: begin - (long < 11 ? 5.5 : 0),
          y: y - 5.5,
          width: size,
          height: 11,
          rx: 5.5,
        }),
      );
      marks.push(mark);
      graph.append(mark);
    }
    box.append(
      graph,
      selected,
      curve,
      h(
        "p",
        { class: "muted legend" },
        h("span", {}, h("i", {}), "This device, estimated"),
        h(
          "span",
          {},
          h("i", { class: "line" }),
          "All without a plug, measured",
        ),
      ),
    );
    if (shown.length) {
      if (shown.length > 1)
        box.append(
          h("p", { class: "muted" }, "Tap another use to see its power."),
        );
      pick(shown[shown.length - 1], marks[marks.length - 1]);
    }
    return box;
  }

  async _load(target, use) {
    const { start, seconds } = use;
    const asked = `${start}`;
    target.dataset.asked = asked;
    if (!target.childElementCount)
      target.replaceChildren(h("div", { class: "waiting muted" }, "Loading …"));
    let graph;
    try {
      graph = this._power(await this._call("curve", { start, seconds }), use);
    } catch (error) {
      graph = h(
        "div",
        { class: "waiting muted" },
        "The readings of this use are not there any more.",
      );
    }
    // Another use can be picked in the meantime.
    if (target.dataset.asked === asked) target.replaceChildren(graph);
  }

  // What the device draws: the readings without what was on before it. If more is
  // on at the same time, nobody can tell them apart, so then it is the average.
  _alone(curve, use) {
    const { watts, step } = curve;
    const inUse = (time) =>
      time >= use.start - step && time < use.start + use.seconds + step;
    const others = (when) =>
      watts.filter((w, i) => w !== null && when(curve.start + i * step));
    const middle = (values) =>
      [...values].sort((a, b) => a - b)[Math.floor(values.length / 2)];
    const sides = [
      others((time) => time < use.start && !inUse(time)),
      others((time) => time > use.start && !inUse(time)),
    ].filter((side) => side.length);
    const before = sides.length ? Math.min(...sides.map(middle)) : 0;
    const parts = [];
    for (const [after, seconds, average] of use.power) {
      const start = use.start + after;
      const points = [];
      watts.forEach((w, i) => {
        const time = curve.start + (i + 0.5) * step;
        if (w === null || time < start || time >= start + seconds) return;
        const left = Math.max(0, w - before);
        points.push([i, left > average * 1.12 ? average : left]);
      });
      const last = parts.at(-1);
      // The steps of one run follow each other. Between bursts, it is off.
      if (last && start - last.end <= 2) {
        last.end = start + seconds;
        last.average = Math.max(last.average, average);
        last.points.push(...points);
      } else parts.push({ start, end: start + seconds, average, points });
    }
    return parts;
  }

  _power(curve, use) {
    const { watts, step } = curve;
    const width = 340;
    const height = 130;
    const left = 44;
    const base = height - 22;
    // The same device has the same height each time, unless a lot more is running.
    const own = use ? this._alone(curve, use) : [];
    const highest =
      Math.max(500, ...own.map((o) => o.average * 1.6), ...watts) * 1.08;
    const every =
      [250, 500, 1000, 2000, 5000].find((e) => highest / e < 4) || 5000;
    const x = (i) =>
      left + (i / Math.max(1, watts.length - 1)) * (width - left - 4);
    const y = (w) => base - (w / highest) * (base - 6);
    const at = (time) =>
      Math.min(watts.length - 1, Math.max(0, (time - curve.start) / step));
    const parts = [];
    let part = [];
    watts.forEach((w, i) => {
      if (w === null) {
        if (part.length > 1) parts.push(part);
        part = [];
      } else part.push(`${x(i).toFixed(1)},${y(w).toFixed(1)}`);
    });
    if (part.length > 1) parts.push(part);
    const lines = [];
    for (let w = 0; w <= highest; w += every) lines.push(w);
    const end = curve.start + watts.length * step;
    return s(
      "svg",
      {
        class: "graph",
        viewBox: `0 0 ${width} ${height}`,
        role: "img",
        "aria-label": `Power from ${this._time(curve.start)} to ${this._time(
          end,
        )}, up to ${(Math.max(0, ...watts) / 1000).toFixed(1)} kW`,
      },
      lines
        .map((w) => [
          s("line", { class: "grid", x1: left, x2: width, y1: y(w), y2: y(w) }),
          s(
            "text",
            { x: left - 6, y: y(w) + 4, "text-anchor": "end" },
            w ? `${w / 1000} kW` : "0",
          ),
        ])
        .flat(),
      own.map(({ start, end: stop, average, points }) => {
        const first = x(at(start));
        const last = Math.max(first + 2, x(at(stop)));
        const inside = points.map(([i, w]) => [
          Math.min(last, Math.max(first, x(i))),
          y(w),
        ]);
        // A moment can be shorter than the time between two points.
        const top = inside.length
          ? inside
          : [
              [first, y(average)],
              [last, y(average)],
            ];
        return s("polygon", {
          class: "own",
          points: [[first, base], ...top, [last, base]]
            .map((point) => point.map((v) => v.toFixed(1)).join(","))
            .join(" "),
        });
      }),
      parts.map((p) =>
        s("polyline", {
          class: use ? "power behind" : "power",
          points: p.join(" "),
        }),
      ),
      s("text", { x: left, y: height - 4 }, this._time(curve.start)),
      s(
        "text",
        { x: width, y: height - 4, "text-anchor": "end" },
        use ? this._time(end) : "now",
      ),
    );
  }

  // ---- The overview

  _overview() {
    const data = this._data;
    const asked = this._asked().length;
    const row = (device) => {
      const [picture, text] = device.found
        ? ["check", `${device.found.kwh_per_day.toFixed(2)} kWh a day`]
        : device.question
          ? ["help", "Is this it?"]
          : device.later
            ? ["clock", "Asks again later"]
            : ["search", "Not found yet"];
      return h(
        "button",
        {
          class: "row",
          onclick: () => this._show("detail", device.name),
        },
        icon(picture),
        h("span", {}, device.name),
        h("span", { class: "muted" }, text),
        icon("next", 20),
      );
    };
    return [
      this._title("Your devices"),
      asked
        ? h(
            "button",
            {
              class: "wide main",
              onclick: () => {
                this._total = asked;
                this._show("question");
              },
            },
            icon("help"),
            asked === 1 ? "Answer 1 question" : `Answer ${asked} questions`,
          )
        : null,
      h("div", { class: "card" }, data.devices.map(row)),
      h(
        "p",
        { class: "muted" },
        `Large loads without a plug use ${data.large_loads.toFixed(
          1,
        )} kWh a day. ${data.unknown.toFixed(
          1,
        )} kWh of that is not explained yet. These are estimates.`,
      ),
      h(
        "button",
        { class: "wide", onclick: () => this._show("live") },
        icon("play"),
        "I am using something now",
      ),
      h(
        "button",
        { class: "wide", onclick: () => this._show("own") },
        icon("plus"),
        "Add or remove devices",
      ),
    ];
  }

  // A use that belongs to another device, and the way back

  _wrong(name) {
    const box = h("div", {});
    const others = this._data.devices.filter((d) => d.found && d.name !== name);
    const show = (use) => {
      const move = (target) => (event) => {
        const { start, seconds } = use;
        this._do(
          event.currentTarget,
          "move",
          { start, seconds, source: name, target },
          () => {
            this._moved = { start, seconds, source: target, target: name };
            this._show("detail", name);
          },
        );
      };
      const chip = (text, target) =>
        h("button", { class: "chip", onclick: move(target) }, text);
      box.replaceChildren(
        h(
          "button",
          {
            class: "wide",
            onclick: () =>
              box.replaceChildren(
                h(
                  "h2",
                  {},
                  `What was it on ${this._format(use.start, {
                    day: "numeric",
                    month: "long",
                  })} at ${this._time(use.start)}?`,
                ),
                h(
                  "div",
                  { class: "chips" },
                  others.map((d) => chip(d.name, d.name)),
                  chip("Something else", null),
                  h(
                    "button",
                    { class: "chip", onclick: () => show(use) },
                    "Cancel",
                  ),
                ),
              ),
          },
          icon("close"),
          `This use was not the ${lower(name)}`,
        ),
      );
    };
    return [box, show];
  }

  _undo(name) {
    const moved = this._moved;
    this._moved = null;
    if (!moved) return null;
    const to = moved.source ? `to the ${lower(moved.source)}` : "away";
    return h(
      "div",
      { class: "card", role: "status" },
      h("p", {}, `The use at ${this._time(moved.start)} was moved ${to}.`),
      h(
        "button",
        {
          class: "chip",
          onclick: (event) =>
            this._do(event.currentTarget, "move", moved, () =>
              this._show("detail", name),
            ),
        },
        "Undo",
      ),
    );
  }

  _again(name) {
    let sure = false;
    const text = h("span", {}, "Forget my answers and ask again");
    return h(
      "button",
      {
        class: "wide",
        onclick: (event) => {
          if (!sure) {
            sure = true;
            text.textContent = `Tap again to forget the ${lower(name)}`;
            return;
          }
          this._do(event.currentTarget, "reset", { name }, () =>
            this._show("detail", name),
          );
        },
      },
      icon("back"),
      text,
    );
  }

  _detail(name) {
    const device = this._data.devices.find((d) => d.name === name);
    const { found } = device;
    const [wrong, picked] = this._wrong(name);
    return [
      this._title(name),
      this._undo(name),
      found && found.uses.length
        ? [
            h("p", {}, found.habit),
            h(
              "p",
              { class: "muted" },
              `Uses about ${found.kwh_per_day.toFixed(2)} kWh a day.`,
            ),
            this._times(found.uses, picked),
            wrong,
            h(
              "p",
              { class: "muted" },
              `Its energy is ready for the Energy dashboard: open Settings, Dashboards, Energy, and add “${name}” under Individual devices. “${name} today” is only for cards and automations.`,
            ),
          ]
        : h(
            "p",
            {},
            found
              ? "It is known, but it did not run lately."
              : device.question
                ? "There is a possible match."
                : "Nothing fits yet. The best way is to show it: use it, and watch it here.",
          ),
      device.question
        ? h(
            "button",
            {
              class: "wide main",
              onclick: () => {
                const rest = this._data.devices.filter((d) => d !== device);
                this._data.devices = [device, ...rest];
                this._show("question");
              },
            },
            icon("help"),
            "Answer the question",
          )
        : null,
      h(
        "button",
        { class: "wide", onclick: () => this._show("live", name) },
        icon("play"),
        "I am using it now",
      ),
      device.answered ? this._again(name) : null,
    ].flat();
  }

  // ---- I am using it now

  _live(name) {
    if (!name) {
      return [
        this._title("What are you using?"),
        h(
          "div",
          { class: "chips" },
          this._data.devices.map((d) =>
            h(
              "button",
              { class: "chip", onclick: () => this._show("live", d.name) },
              d.name,
            ),
          ),
        ),
        h(
          "button",
          { class: "wide", onclick: () => this._show("own") },
          icon("plus"),
          "Another device",
        ),
      ];
    }
    this._since = Date.now() / 1000 - LIVE_BEFORE;
    this._using = name;
    this._curve = h(
      "div",
      { class: "card" },
      h("div", { class: "waiting muted" }, "Loading …"),
    );
    this._runs = h("div", { class: "live", "aria-live": "polite" });
    this._timer = setTimeout(() => this._poll(), 0);
    return [
      this._title(`Use the ${lower(name)} now`),
      h(
        "p",
        {},
        "Let it run to the end. It appears below a few seconds after it stops.",
      ),
      this._curve,
      this._runs,
      h(
        "p",
        { class: "muted" },
        "It works best while nothing else large is running. Two or three uses make it more certain.",
      ),
    ];
  }

  async _poll() {
    clearTimeout(this._timer);
    const drawn = this._drawn;
    let live;
    try {
      live = await this._call("live", { since: this._since });
    } catch (error) {
      live = null;
    }
    // Another screen can be open by now.
    if (drawn !== this._drawn || !this.isConnected) return;
    if (live) {
      this._curve.replaceChildren(this._power(live.curve));
      const key = JSON.stringify(live.runs);
      // Only if something is new, so that a button does not move under a finger.
      if (key !== this._runs.dataset.key) {
        this._runs.dataset.key = key;
        this._runs.replaceChildren(
          ...live.runs
            .slice()
            .reverse()
            .map(([start, seconds]) =>
              h(
                "button",
                {
                  class: "wide main",
                  onclick: (event) =>
                    this._do(
                      event.currentTarget,
                      "learn",
                      { name: this._using, start },
                      () => this._show("learned", this._using),
                    ),
                },
                icon("check"),
                `That was it: ${this._time(start)}, ${lasts(seconds)}`,
              ),
            ),
        );
      }
    }
    this._timer = setTimeout(() => this._poll(), LIVE_EVERY);
  }

  _learned(name) {
    const device = this._data.devices.find((d) => d.name === name);
    const uses = device.found?.uses || [];
    return [
      this._title(
        uses.length > 1
          ? `Found ${uses.length} uses of the ${lower(name)}`
          : `The ${lower(name)} is saved`,
      ),
      uses.length > 1
        ? h("p", {}, device.found.habit)
        : h("p", {}, "From now on, the ledger looks for more uses like this."),
      uses.length > 1 ? this._times(uses) : null,
      h(
        "button",
        { class: "wide", onclick: () => this._show("live", name) },
        icon("play"),
        "Show another use",
      ),
      h(
        "button",
        { class: "wide main", onclick: () => this._show("overview") },
        "Done",
      ),
    ];
  }
}

if (!customElements.get("home-power-ledger-panel"))
  customElements.define("home-power-ledger-panel", PowerLedgerPanel);
