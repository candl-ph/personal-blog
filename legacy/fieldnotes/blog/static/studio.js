"use strict";

let state,
  tab = "articles",
  selected = null,
  dirty = false,
  filter = "all",
  query = "",
  busy = false;
const workspace = document.querySelector("#workspace");
const nicheOptions = [
  "Building & self-hosting",
  "AI & automation",
  "Software development",
  "Productivity & learning",
  "Business & entrepreneurship",
  "Personal finance",
  "Health & fitness",
  "Travel & local guides",
];
const audienceOptions = [
  "Beginners exploring the topic",
  "Developers and technical practitioners",
  "Homelab enthusiasts and self-hosters",
  "Small business owners and entrepreneurs",
  "Experienced practitioners seeking deeper insights",
  "General readers looking for practical guidance",
];
const $ = (selector, root = document) => root.querySelector(selector);
const node = (tag, text, cls) => {
  const element = document.createElement(tag);
  if (text !== undefined) element.textContent = text;
  if (cls) element.className = cls;
  return element;
};
const date = (value) =>
  value
    ? new Date(value).toLocaleString([], {
        dateStyle: "medium",
        timeStyle: "short",
      })
    : "—";
const statusName = (value) =>
  ({
    review: "Needs your review",
    draft: "Draft",
    approved: "Approved",
    scheduled: "Scheduled",
    published: "Published",
  })[value] || value;

function notify(message, error = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = error ? "toast error" : "toast";
  toast.hidden = false;
  toast.scrollIntoView({ block: "nearest", behavior: "smooth" });
}

async function api(path, method = "GET", body) {
  const response = await fetch(path, {
    method,
    headers: {
      "Content-Type": "application/json",
      "X-CSRF-Token": state?.csrf || "",
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 401) {
    location.href = "/login";
    throw new Error("Please sign in again.");
  }
  const result = await response.json();
  if (!response.ok)
    throw new Error(result.error || "Something went wrong. Please try again.");
  return result;
}

async function action(fn) {
  if (busy) return;
  busy = true;
  workspace.setAttribute("aria-busy", "true");
  try {
    await fn();
  } catch (error) {
    notify(error.message, true);
  } finally {
    busy = false;
    workspace.removeAttribute("aria-busy");
  }
}

async function load() {
  state = await api("/api/state");
  $("#publication-name").textContent = state.site.title;
  $("#provider-label").textContent =
    state.provider === "disabled"
      ? "AI drafting is off"
      : `Draft provider: ${state.provider}`;
}

function canLeave() {
  return !dirty || confirm("You have unsaved changes. Discard them?");
}

function pageHeading(eyebrow, title, description, buttonText, onClick) {
  const heading = node("div", undefined, "workspace-heading");
  const copy = node("div");
  copy.append(
    node("span", eyebrow, "eyebrow"),
    node("h1", title),
    node("p", description),
  );
  heading.append(copy);
  if (buttonText) {
    const button = node("button", buttonText, "button");
    button.onclick = onClick;
    heading.append(button);
  }
  workspace.append(heading);
}

function render() {
  workspace.replaceChildren();
  for (const button of document.querySelectorAll("[data-tab]")) {
    button.classList.toggle("active", button.dataset.tab === tab);
    if (button.dataset.tab === tab) button.setAttribute("aria-current", "page");
    else button.removeAttribute("aria-current");
  }
  ({
    articles: renderArticles,
    niches: renderNiches,
    activity: renderActivity,
    settings: renderSettings,
  })[tab]();
}

function renderArticles() {
  pageHeading(
    "A SPACE FOR YOUR IDEAS",
    "A little progress, one fieldnote at a time.",
    "Write from scratch, shape an assisted draft, or return to an idea you started.",
    "New article",
    () => {
      if (!canLeave()) return;
      selected = null;
      dirty = false;
      renderEditor();
      $("#article-title").focus();
    },
  );
  const stats = node("div", undefined, "stats");
  for (const [label, count, description] of [
    [
      "In progress",
      state.articles.filter((a) => a.status === "draft").length,
      "Ideas taking shape",
    ],
    [
      "To review",
      state.articles.filter((a) => ["review", "approved"].includes(a.status))
        .length,
      "Waiting for your perspective",
    ],
    [
      "Scheduled",
      state.articles.filter((a) => a.status === "scheduled").length,
      "Ready for their moment",
    ],
    [
      "Published",
      state.articles.filter((a) => a.has_published_version).length,
      "Out in the world",
    ],
  ]) {
    const stat = node("div", undefined, "stat");
    stat.append(
      node("span", label),
      node("strong", String(count)),
      node("small", description),
    );
    stats.append(stat);
  }
  workspace.append(stats);
  const desk = node("div", undefined, "writing-layout");
  const list = node("section", undefined, "article-list");
  list.setAttribute("aria-label", "Your articles");
  list.innerHTML =
    '<div class="list-heading"><h2>Your fieldnotes</h2><label class="sr-only" for="article-filter">Filter articles</label><select id="article-filter"><option value="all">All statuses</option><option value="draft">Drafts</option><option value="review">Needs review</option><option value="approved">Approved</option><option value="scheduled">Scheduled</option><option value="published">Has live version</option></select></div><label class="sr-only" for="article-search">Find an article</label><input id="article-search" type="search" placeholder="Find an article…"><div id="article-items"></div>';
  $("#article-filter", list).value = filter;
  $("#article-search", list).value = query;
  $("#article-filter", list).onchange = (event) => {
    filter = event.target.value;
    renderArticleItems();
  };
  $("#article-search", list).oninput = (event) => {
    query = event.target.value;
    renderArticleItems();
  };
  desk.append(list, node("div", undefined, "editor-host"));
  workspace.append(desk);
  renderArticleItems();
  renderEditor();
}

function renderArticleItems() {
  const items = $("#article-items");
  items.replaceChildren();
  const articles = state.articles.filter(
    (a) =>
      (filter === "all" ||
        (filter === "published"
          ? a.has_published_version
          : a.status === filter)) &&
      a.title.toLowerCase().includes(query.toLowerCase()),
  );
  if (!articles.length) {
    const empty = node("div", undefined, "list-empty");
    empty.append(
      node("span", "✎", "empty-icon"),
      node("h3", "Room for your next idea."),
      node(
        "p",
        state.articles.length
          ? "No articles match this filter."
          : "Start a fieldnote here. Assisted drafts will appear alongside your own writing.",
      ),
    );
    items.append(empty);
  }
  for (const article of articles) {
    const button = node(
      "button",
      undefined,
      `article-item ${article.id === selected ? "selected" : ""}`,
    );
    button.append(
      node("span", statusName(article.status), `badge ${article.status}`),
      node("strong", article.title),
      node(
        "small",
        `${article.origin === "manual" ? "Your writing" : "AI-assisted"} · ${date(article.updated_at)}`,
      ),
    );
    button.onclick = () => {
      if (!canLeave()) return;
      selected = article.id;
      dirty = false;
      renderArticleItems();
      renderEditor();
    };
    items.append(button);
  }
}

function editorData() {
  const form = $("#article-form");
  const old = state.articles.find((a) => a.id === selected);
  const data = Object.fromEntries(new FormData(form));
  data.niche_id = data.niche_id ? Number(data.niche_id) : null;
  data.sources = data.sources
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => {
      const parts = line.split("|").map((part) => part.trim());
      const url = parts.length > 1 ? parts[1] : parts[0];
      const previous = old?.sources.find((source) => source.url === url);
      return {
        title: parts.length > 1 ? parts[0] : previous?.title || url,
        url,
        excerpt: previous?.excerpt || "",
      };
    });
  data.version = old?.version;
  return data;
}

async function saveDraft() {
  const result = await api(
    selected ? `/api/articles/${selected}` : "/api/articles",
    selected ? "PUT" : "POST",
    editorData(),
  );
  selected = result.id;
  dirty = false;
  await load();
  render();
  return result;
}

function renderEditor() {
  const host = $(".editor-host");
  host.replaceChildren($("#editor-template").content.cloneNode(true));
  const article = state.articles.find((a) => a.id === selected);
  const form = $("#article-form");
  $("#editor-heading").textContent = article
    ? "Shape your fieldnote"
    : "Start something worth sharing";
  const select = $("#article-niche");
  select.append(new Option("General notes", ""));
  state.niches.forEach((niche) =>
    select.append(new Option(niche.name, niche.id)),
  );
  for (const name of ["title", "summary", "body", "slug", "contribution"])
    form.elements[name].value = article?.[name] || "";
  form.elements.author.value = article?.author || state.site.author;
  select.value = article?.niche_id || "";
  form.elements.sources.value =
    article?.sources
      .map((source) => `${source.title} | ${source.url}`)
      .join("\n") || "";
  $("#article-slug").readOnly = !!article?.has_published_version;
  $("#revision-note").hidden = !article?.has_published_version;
  $("#editor-status").textContent = statusName(article?.status || "draft");
  $("#editor-status").className = `badge ${article?.status || "draft"}`;
  $("#save-state").textContent = article
    ? `Saved ${date(article.updated_at)}`
    : "Not saved yet";
  form.oninput = () => {
    dirty = true;
    $("#save-state").textContent = "Unsaved changes";
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    action(async () => {
      await saveDraft();
      notify("Fieldnote saved.");
    });
  };
  $("#preview-button").onclick = () =>
    action(async () => {
      const panel = $("#preview-panel");
      if (!panel.hidden) {
        panel.hidden = true;
        $("#preview-button").textContent = "Preview writing";
        return;
      }
      const result = await api("/api/preview", "POST", {
        body: form.elements.body.value,
      });
      panel.innerHTML = result.html; // Server renders with raw HTML disabled and unsafe links rejected.
      panel.hidden = false;
      $("#preview-button").textContent = "Close preview";
    });
  if (!article) return;
  $("#review-controls").hidden = false;
  $("#publish-button").disabled = !["approved", "scheduled"].includes(
    article.status,
  );
  $("#schedule-button").disabled = !["approved", "scheduled"].includes(
    article.status,
  );
  $("#unschedule-button").hidden = article.status !== "scheduled";
  $("#schedule-status").textContent = article.scheduled_at
    ? `Scheduled for ${date(article.scheduled_at)}. The publishing worker must be running.`
    : "Only the approved revision can be published. Editing it requires a new approval.";
  const postAction = async (name, extra = {}) => {
    const current = await saveDraft();
    const result = await api(`/api/articles/${selected}/${name}`, "POST", {
      version: current.version,
      ...extra,
    });
    if (name !== "check") {
      await load();
      render();
    }
    return result;
  };
  $("#check-button").onclick = () =>
    action(async () => {
      const result = await postAction("check");
      const report = $("#overlap-report");
      report.replaceChildren(node("p", result.note));
      if (!result.matches.length)
        report.append(
          node(
            "strong",
            "No significant wording overlap found in the checked material.",
          ),
        );
      for (const match of result.matches) {
        report.append(
          node(
            "p",
            `${match.flagged ? "Review needed" : "Related wording"}: ${match.title} · ${Math.round(match.score * 100)}% similarity`,
          ),
        );
      }
    });
  $("#approve-button").onclick = () => {
    const acknowledged = $("#ack-overlap").checked;
    action(async () => {
      await postAction("approve", { acknowledge: acknowledged });
      notify(
        "This revision is approved. You can publish it now or choose a time.",
      );
    });
  };
  $("#publish-button").onclick = () =>
    action(async () => {
      await postAction("publish");
      notify("Your fieldnote is live.");
    });
  $("#schedule-button").onclick = () => {
    const value = $("#publish-time").value;
    if (!value) {
      notify("Choose a date and time first.", true);
      return;
    }
    action(async () => {
      await postAction("schedule", {
        scheduled_at: new Date(value).toISOString(),
      });
      notify("Publication scheduled. Keep the worker running.");
    });
  };
  $("#unschedule-button").onclick = () =>
    action(async () => {
      await postAction("unschedule");
      notify("Schedule cancelled. The revision remains approved.");
    });
}

function labeled(form, label, name, value, options = {}) {
  const wrapper = node("div", undefined, "form-field");
  const id = `${form.id}-${name}`;
  const element = node(options.multiline ? "textarea" : "input");
  element.id = id;
  element.name = name;
  element.value = value ?? "";
  if (options.multiline) element.rows = options.rows || 3;
  else element.type = options.type || "text";
  if (options.required) element.required = true;
  if (options.max) element.maxLength = options.max;
  const caption = node("label", label);
  caption.htmlFor = id;
  wrapper.append(caption, element);
  if (options.hint) wrapper.append(node("p", options.hint, "hint"));
  form.append(wrapper);
  return element;
}

function presetField(form, label, name, value, choices, options = {}) {
  const wrapper = node("div", undefined, "form-field");
  const select = node("select");
  select.id = `${form.id}-${name}-preset`;
  select.required = !!options.required;
  select.append(new Option(`Choose ${label.toLowerCase()}…`, ""));
  choices.forEach((choice) => select.append(new Option(choice, choice)));
  select.append(new Option("Custom…", "custom"));
  const caption = node("label", label);
  caption.htmlFor = select.id;
  wrapper.append(caption, select);
  form.append(wrapper);

  const custom = labeled(
    form, `Custom ${label.toLowerCase()}`, name, value, options,
  );
  let customValue = value && !choices.includes(value) ? value : "";
  select.value = value ? (choices.includes(value) ? value : "custom") : "";
  const update = () => {
    const isCustom = select.value === "custom";
    custom.parentElement.hidden = !isCustom;
    custom.required = !!options.required && isCustom;
    custom.value = isCustom ? customValue : select.value;
  };
  custom.addEventListener("input", () => {
    customValue = custom.value;
  });
  select.addEventListener("change", () => {
    update();
    dirty = true;
  });
  update();
}

function renderNiches() {
  pageHeading(
    "GIVE YOUR WRITING A DIRECTION",
    "Good ideas need a little context.",
    "Choose a niche and audience, or add your own. Automation uses your saved choices to create new drafts without changing your writing.",
  );
  if (state.provider === "disabled")
    workspace.append(
      node(
        "p",
        "AI drafting is off. You can configure niches now; enable and authenticate a provider on the worker host when ready.",
        "notice",
      ),
    );
  const grid = node("div", undefined, "niche-grid");
  for (const niche of [
    ...state.niches,
    {
      id: null,
      name: "",
      audience: "",
      tone: "",
      exclusions: "",
      feeds: [],
      interval_hours: 168,
    },
  ]) {
    const form = node("form", undefined, "panel niche-card");
    form.id = `niche-${niche.id || "new"}`;
    form.append(
      node(
        "span",
        niche.id ? "CONTENT DIRECTION" : "MAKE ROOM FOR ANOTHER IDEA",
        "eyebrow",
      ),
      node("h2", niche.name || "Add a niche"),
    );
    presetField(form, "Niche", "name", niche.name, nicheOptions, {
      required: true,
      max: 100,
    });
    presetField(form, "Audience", "audience", niche.audience, audienceOptions, {
      multiline: true,
      rows: 2,
      max: 1000,
    });
    labeled(form, "Voice & tone", "tone", niche.tone, { max: 1000 });
    labeled(form, "What should we avoid?", "exclusions", niche.exclusions, {
      multiline: true,
      rows: 2,
      max: 2000,
    });
    labeled(form, "Trusted RSS / Atom feeds", "feeds", niche.feeds.join("\n"), {
      multiline: true,
      hint: "One public feed URL per line. Drafts use feed excerpts; they do not pretend to have read full linked articles.",
    });
    const interval = labeled(
      form,
      "Hours between assisted drafts",
      "interval_hours",
      niche.interval_hours,
      { type: "number" },
    );
    interval.min = "24";
    interval.max = "8760";
    const check = node("label", undefined, "check-label");
    const checkbox = node("input");
    checkbox.type = "checkbox";
    checkbox.name = "enabled";
    checkbox.checked = !!niche.enabled;
    check.append(
      checkbox,
      document.createTextNode("Enable recurring draft generation"),
    );
    form.append(check);
    const controls = node("div", undefined, "form-actions");
    const save = node(
      "button",
      niche.id ? "Save niche" : "Create niche",
      "button secondary",
    );
    save.type = "submit";
    controls.append(save);
    if (niche.id) {
      const generate = node("button", "Queue a draft", "button");
      generate.type = "button";
      generate.onclick = () =>
        action(async () => {
          await api(`/api/niches/${niche.id}/generate`, "POST", {});
          await load();
          tab = "activity";
          dirty = false;
          render();
          notify("Draft queued. The worker will process it.");
        });
      controls.append(generate);
    }
    form.append(
      controls,
      node(
        "p",
        niche.next_run_at && niche.enabled
          ? `Next draft window: ${date(niche.next_run_at)}`
          : "Recurring drafts are opt-in. Publication always needs approval.",
        "hint",
      ),
    );
    form.oninput = () => {
      dirty = true;
    };
    form.onsubmit = (event) => {
      event.preventDefault();
      const data = Object.fromEntries(new FormData(form));
      data.feeds = data.feeds
        .split("\n")
        .map((f) => f.trim())
        .filter(Boolean);
      data.interval_hours = Number(data.interval_hours);
      data.enabled = checkbox.checked;
      action(async () => {
        await api(
          niche.id ? `/api/niches/${niche.id}` : "/api/niches",
          niche.id ? "PUT" : "POST",
          data,
        );
        dirty = false;
        await load();
        render();
        notify("Niche saved.");
      });
    };
    grid.append(form);
  }
  workspace.append(grid);
}

function renderActivity() {
  pageHeading(
    "THE QUIET WORK IN THE BACKGROUND",
    "A clear view of every draft job.",
    "Sources, generation, and failures stay visible. Failed jobs retry up to three times.",
    "Refresh activity",
    () =>
      action(async () => {
        await load();
        render();
        notify("Activity refreshed.");
      }),
  );
  const heartbeat = node("div", undefined, "notice");
  if (!state.workers.length)
    heartbeat.textContent =
      "No worker heartbeat yet. Start the publisher or host worker to process scheduled posts and queued drafts.";
  else
    for (const worker of state.workers) {
      const stale =
        Date.now() - new Date(worker.last_seen).getTime() > 10 * 60 * 1000;
      heartbeat.append(
        node(
          "p",
          `${worker.kind === "disabled" ? "Publisher" : worker.kind + " worker"} · Last seen ${date(worker.last_seen)}${stale ? " · heartbeat is stale; check the worker" : ""}`,
        ),
      );
    }
  workspace.append(heartbeat);
  const list = node("div", undefined, "panel activity-list");
  if (!state.jobs.length) {
    list.append(
      node("h2", "Nothing running behind the scenes."),
      node(
        "p",
        "Add trusted feeds under Niches & sources, then queue a draft or enable a recurring schedule.",
      ),
    );
  }
  for (const job of state.jobs) {
    const item = node("article", undefined, "job-row");
    const copy = node("div");
    copy.append(
      node("h2", job.niche),
      node(
        "p",
        `Job #${job.id} · Attempt ${job.attempts}/3 · Queued ${date(job.created_at)}`,
      ),
    );
    if (job.status === "queued")
      copy.append(
        node(
          "small",
          `Available after ${date(job.available_at)} · requires a running worker`,
        ),
      );
    if (job.error) copy.append(node("p", job.error, "form-error"));
    item.append(copy, node("span", job.status, `badge ${job.status}`));
    if (job.article_id) {
      const open = node("button", "Review draft", "button secondary small");
      open.onclick = () => {
        selected = job.article_id;
        tab = "articles";
        render();
      };
      item.append(open);
    }
    list.append(item);
  }
  workspace.append(list);
}

function renderSettings() {
  pageHeading(
    "MAKE IT YOUR OWN",
    "Your publication, in your voice.",
    "A few words that make this corner of the internet feel like you.",
  );
  const form = node("form", undefined, "panel settings-form");
  form.id = "settings";
  labeled(form, "Publication name", "title", state.site.title, {
    required: true,
    max: 100,
  });
  labeled(form, "A short description", "description", state.site.description, {
    multiline: true,
    required: true,
    max: 300,
  });
  labeled(form, "Default author", "author", state.site.author, {
    required: true,
    max: 100,
  });
  labeled(form, "About this publication", "about", state.site.about, {
    multiline: true,
    required: true,
    max: 2000,
  });
  const save = node("button", "Save publication", "button");
  save.type = "submit";
  form.append(save);
  form.oninput = () => {
    dirty = true;
  };
  form.onsubmit = (event) => {
    event.preventDefault();
    action(async () => {
      await api("/api/settings", "PUT", Object.fromEntries(new FormData(form)));
      dirty = false;
      await load();
      render();
      notify("Publication updated.");
    });
  };
  workspace.append(form);
  const exportCard = node("div", undefined, "panel export-card");
  exportCard.append(
    node("h2", "Your writing goes with you."),
    node(
      "p",
      "Download Markdown articles, editorial metadata, and niche settings. For a full recovery backup, use the documented database backup command.",
    ),
  );
  const link = node("a", "Download writing archive", "button secondary");
  link.href = "/api/export";
  exportCard.append(link);
  workspace.append(exportCard);
}

for (const button of document.querySelectorAll("[data-tab]"))
  button.onclick = () => {
    if (!canLeave()) return;
    tab = button.dataset.tab;
    dirty = false;
    $("#toast").hidden = true;
    render();
  };
$("#logout").onclick = () => {
  if (!canLeave()) return;
  action(async () => {
    await api("/api/logout", "POST", {});
    dirty = false;
    location.href = "/login";
  });
};
window.addEventListener("beforeunload", (event) => {
  if (dirty) {
    event.preventDefault();
    event.returnValue = "";
  }
});
action(async () => {
  await load();
  render();
});
