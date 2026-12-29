"use strict";

const $ = (id) => document.getElementById(id);
const testid = (name, root = document) => root.querySelector(`[data-testid="${name}"]`);
const rows = new Map(); // incident id -> strip element, reused so focus and timelines survive
const openIds = new Set(); // incidents whose timeline is unfolded
const busy = new Set(); // incidents with a change in flight
let me = null;
let session = 0; // bumps on sign-in and sign-out: late answers for another user are dropped
let wanted = 0; // bumps on every list load: the newest one wins
let latest;

function el(tag, props = {}, ...children) {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children);
  return node;
}

function marked(tag, name, props, ...children) {
  const node = el(tag, props, ...children);
  node.dataset.testid = name;
  return node;
}

async function api(path, method = "GET", body) {
  const mine = session;
  let response, data;
  try {
    response = await fetch(path, {
      method,
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body && JSON.stringify(body),
    });
    data = await response.json();
  } catch {
    if (!response || response.ok) {
      throw new Error("Could not reach the server. Check your connection and try again.");
    }
  }
  if (response.ok) return data;
  if (response.status === 401 && me && mine === session) {
    signedOut("Your session ended. Sign in again.");
  }
  const message = typeof data?.detail === "string" ? data.detail
    : `The server could not do that (error ${response.status}). Try again.`;
  throw Object.assign(new Error(message), { status: response.status });
}

function say(name, message) {
  const node = testid(name);
  node.textContent = message;
  node.hidden = !message;
}

function signedOut(message = "") {
  me = null;
  session++;
  wanted++;
  latest = undefined;
  rows.clear();
  openIds.clear();
  busy.clear();
  $("list").replaceChildren();
  $("create-form").reset();
  $("login-form").reset();
  $("search").value = "";
  for (const id of ["status", "priority", "assignee"]) $(id).value = "all";
  for (const name of ["identity", "total", "open", "resolved", "urgent"]) testid(name).textContent = "";
  testid("create").disabled = false;
  say("notice", "");
  say("empty", "");
  say("login-error", message);
  $("desk").hidden = true;
  $("signin").hidden = false;
  testid("username").focus();
}

async function signedIn(user) {
  me = user;
  session++;
  say("login-error", "");
  $("login-form").reset();
  testid("identity").replaceChildren(el("b", { textContent: me.username }),
    `, ${me.role === "lead" ? "Lead" : "Engineer"}`);
  $("create-form").hidden = me.role !== "lead";
  $("desk").classList.toggle("is-lead", me.role === "lead");
  $("signin").hidden = true;
  $("desk").hidden = false;
  await load();
}

// Returns once the newest load has been drawn, even if this one was overtaken.
function load() {
  latest = draw(++wanted);
  return latest;
}

async function draw(turn) {
  const params = new URLSearchParams();
  if ($("search").value) params.set("q", $("search").value);
  for (const id of ["status", "priority", "assignee"]) {
    if ($(id).value !== "all") params.set(id, $(id).value);
  }
  try {
    const [items, counts] = await Promise.all([
      api(`/api/incidents${params.size ? "?" : ""}${params}`), api("/api/metrics")]);
    const histories = new Map(await Promise.all(items.filter((i) => openIds.has(i.id))
      .map(async (i) => [i.id, await api(`/api/incidents/${i.id}/history`)])));
    if (turn !== wanted) return latest;
    render(items, counts, histories);
  } catch (error) {
    if (turn !== wanted) return latest;
    if (me) say("notice", error.message);
  }
}

function render(items, counts, histories) {
  for (const name of ["total", "open", "resolved", "urgent"]) testid(name).textContent = counts[name];
  const list = $("list");
  const focused = document.activeElement;
  const hadFocus = list.contains(focused);
  const keep = new Set(items.map((i) => i.id));
  for (const [id, strip] of rows) {
    if (!keep.has(id)) {
      strip.remove();
      rows.delete(id);
    }
  }
  items.forEach((item, index) => {
    const strip = rows.get(item.id) || newStrip(item.id);
    fill(strip, item, histories.get(item.id));
    // only move a strip that is out of place: moving one drops its focus
    if (list.children[index] !== strip) list.insertBefore(strip, list.children[index] || null);
  });
  say("empty", items.length ? ""
    : counts.total ? "No incidents match your search and filters."
      : me.role === "lead" ? "No incidents yet. Create the first one to start the rack."
        : "No incidents yet. New ones appear here once a lead creates them.");
  // a focused strip or action that went away must not leave the keyboard at the top of the page
  if (hadFocus && (!focused.isConnected || focused.hidden)) {
    const strip = focused.closest("li.strip");
    (strip?.isConnected ? testid("details", strip) : $("search")).focus();
  }
}

function newStrip(id) {
  const name = marked("h3", "name", { id: `name-${id}` });
  const button = (test, run) => {
    const node = marked("button", test, { type: "button" });
    node.setAttribute("aria-describedby", name.id);
    node.addEventListener("click", run);
    return node;
  };
  const strip = marked("li", "incident", { className: "strip" });
  const reassign = button("reassign", () =>
    change(strip, reassign, { assignee: strip.item.assignee === "alex" ? "sam" : "alex" }));
  const toggle = button("toggle", () =>
    change(strip, toggle, { status: strip.item.status === "open" ? "resolved" : "open" }));
  const details = button("details", () => unfold(strip));
  const timeline = marked("div", "history", { className: "history", id: `history-${id}`, hidden: true });
  details.setAttribute("aria-controls", timeline.id);
  strip.append(
    el("p", { className: "tag" }),
    el("div", { className: "what" }, name, el("p", { className: "meta" })),
    el("div", { className: "actions" }, reassign, toggle, details),
    timeline);
  rows.set(id, strip);
  return strip;
}

function fill(strip, item, history) {
  const changed = strip.item && strip.item.version !== item.version;
  strip.item = item;
  strip.dataset.priority = item.priority;
  strip.classList.toggle("done", item.status === "resolved");
  strip.querySelector(".tag").textContent = item.priority;
  testid("name", strip).textContent = item.title;
  strip.querySelector(".meta").replaceChildren(
    el("span", { textContent: `#${item.id}` }),
    el("span", { className: "state", textContent: item.status === "open" ? "Open" : "Resolved" }),
    el("span", {}, "Assigned to ", el("b", { textContent: item.assignee })));

  const lead = me.role === "lead";
  const reassign = testid("reassign", strip);
  reassign.textContent = `Reassign to ${item.assignee === "alex" ? "sam" : "alex"}`;
  reassign.hidden = !(lead && item.status === "open");
  const toggle = testid("toggle", strip);
  toggle.textContent = item.status === "open" ? "Resolve" : "Reopen";
  toggle.hidden = !(lead || (item.status === "open" && item.assignee === me.username));
  reassign.disabled = toggle.disabled = busy.has(item.id);

  const open = openIds.has(item.id);
  const details = testid("details", strip);
  details.textContent = open ? "Hide history" : "Show history";
  details.setAttribute("aria-expanded", open);
  const timeline = testid("history", strip);
  timeline.hidden = !open;
  if (history) timeline.replaceChildren(el("ol", {}, ...history.map(entry)));

  if (changed) {
    strip.classList.remove("flash");
    void strip.offsetWidth; // restart the animation
    strip.classList.add("flash");
  }
}

function entry(event) {
  const when = el("time", {
    textContent: new Date(event.timestamp).toLocaleString([], {
      day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", second: "2-digit" }),
    title: event.timestamp,
  });
  when.setAttribute("datetime", event.timestamp);
  return marked("li", "event", {},
    el("span", {}, el("b", { textContent: event.actor }), ` ${event.action} this incident`),
    when, el("span", { className: "version", textContent: `version ${event.version}` }));
}

async function unfold(strip) {
  const { id } = strip.item;
  const timeline = testid("history", strip);
  if (!openIds.delete(id)) {
    openIds.add(id);
    timeline.replaceChildren(el("p", { textContent: "Loading history" }));
  }
  timeline.hidden = !openIds.has(id);
  say("notice", "");
  const button = testid("details", strip);
  button.disabled = true;
  await load();
  button.disabled = false;
  refocus(button);
}

// A disabled button drops focus; give it back once the request is over.
function refocus(button) {
  if (document.activeElement !== document.body || !button.isConnected) return;
  const strip = button.closest("li.strip");
  (button.hidden && strip ? testid("details", strip) : button).focus();
}

async function change(strip, button, update) {
  const mine = session;
  const { id, version } = strip.item;
  busy.add(id);
  testid("reassign", strip).disabled = testid("toggle", strip).disabled = true;
  say("notice", "");
  let problem = "";
  try {
    await api(`/api/incidents/${id}`, "PATCH", { version, ...update });
  } catch (error) {
    problem = error.status === 409
      ? "Someone changed this incident first. This is the latest version, so check it and try again."
      : error.message;
  }
  if (mine !== session) return;
  await load(); // success or not, show what is saved
  if (mine !== session) return;
  busy.delete(id);
  const shown = rows.get(id); // a filter change may have replaced the strip meanwhile
  if (shown) testid("reassign", shown).disabled = testid("toggle", shown).disabled = false;
  if (problem) say("notice", problem);
  refocus(button);
}

$("create-form").addEventListener("submit", async (submit) => {
  submit.preventDefault();
  const mine = session;
  const form = submit.target;
  const button = testid("create");
  button.disabled = true;
  say("notice", "");
  try {
    await api("/api/incidents", "POST", Object.fromEntries(new FormData(form)));
    if (mine !== session) return;
    testid("title").value = "";
    await load();
  } catch (error) {
    if (mine !== session) return;
    say("notice", `The incident was not created. ${error.message}`);
  }
  if (mine !== session) return;
  button.disabled = false;
  refocus(button);
});

$("login-form").addEventListener("submit", async (submit) => {
  submit.preventDefault();
  const button = testid("login");
  button.disabled = true;
  say("login-error", "");
  try {
    const user = await api("/api/login", "POST", Object.fromEntries(new FormData(submit.target)));
    const loaded = signedIn(user);
    (user.role === "lead" ? testid("title") : $("search")).focus();
    await loaded;
  } catch (error) {
    say("login-error", error.status === 401 ? "Wrong username or password." : error.message);
    testid("password").focus();
  }
  button.disabled = false;
});

$("logout").addEventListener("click", async () => {
  $("logout").disabled = true;
  say("notice", "");
  try {
    await api("/api/logout", "POST");
    signedOut();
  } catch (error) {
    if (me) say("notice", `You are still signed in. ${error.message}`);
  }
  $("logout").disabled = false;
  if (me) refocus($("logout"));
});

$("search").addEventListener("input", () => {
  say("notice", "");
  load();
});
for (const id of ["status", "priority", "assignee"]) {
  $(id).addEventListener("change", () => {
    say("notice", "");
    load();
  });
}

api("/api/me").then(signedIn, (error) => signedOut(error.status === 401 ? "" : error.message));
