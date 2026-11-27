const byId = id => document.getElementById(id);
let status = null;
let monitoring = false;

const escapeHtml = value => String(value ?? "").replace(/[&<>"']/g, character => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
})[character]);

async function api(path, body) {
  const response = await fetch("/api/admin/" + path, {
    method: body ? "POST" : "GET",
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body ? JSON.stringify(body) : undefined
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "The request failed.");
  return result;
}

function message(text) {
  byId("message").textContent = text;
}

async function refresh() {
  status = await api("status");
  byId("login").hidden = status.unlocked;
  byId("dashboard").hidden = !status.unlocked;
  byId("names").hidden = true;
  byId("loginTitle").textContent = "Unlock Parent Admin";
  byId("setupHelp").textContent = "Use the existing parent PIN from your VPS to open backups, API settings, stickers and books.";
  byId("unlock").textContent = "Unlock";
  byId("keyStatus").textContent = status.api_key_set
    ? "Your saved VPS API key is available. Enter a key above to replace it."
    : "Add your API key to enable generation.";
  byId("stats").innerHTML = [
    ["Stickers", status.stickers],
    ["Album entries", status.album_entries],
    ["Books", status.book_count]
  ].map(([label, number]) =>
    '<div class="stat"><b>' + number + "</b>" + label + "</div>"
  ).join("");
  renderJobs();
}

function renderJobs() {
  byId("jobs").innerHTML = status.jobs.length
    ? status.jobs.map(job =>
      '<article class="job"><div class="job-title">' +
      escapeHtml(job.type.replaceAll("-", " ")) + "</div><p>" +
      escapeHtml(job.label) + " · " + escapeHtml(job.status) +
      '</p><progress max="100" value="' + job.done +
      '" aria-label="Generation progress"></progress>' +
      (job.error ? '<p class="error">' + escapeHtml(job.error) + "</p>" : "") +
      (job.download_url
        ? '<a class="button" href="' + escapeHtml(job.download_url) + '" download>Download backup</a>'
        : "") +
      (job.status !== "complete"
        ? '<button data-job="' + escapeHtml(job.id) + '">' +
          (job.status === "failed" ? "Retry" : "Watch progress") + "</button>"
        : "") + "</article>"
    ).join("")
    : "<p>No generation tasks yet.</p>";
  byId("jobs").querySelectorAll("[data-job]").forEach(button => {
    button.disabled = monitoring;
    button.onclick = () => monitorJob(button.dataset.job, true);
  });
}

async function monitorJob(id, retry = false) {
  if (monitoring) return;
  monitoring = true;
  renderJobs();
  message("The VPS is running this task. You can leave it running in the background.");
  const background = document.createElement("button");
  background.textContent = "Leave running in background";
  let detached = false;
  background.onclick = () => {
    detached = true;
    background.disabled = true;
  };
  byId("message").append(" ", background);
  try {
    let result;
    do {
      result = await api("step", { id, retry });
      retry = false;
      const index = status.jobs.findIndex(job => job.id === id);
      if (index >= 0) status.jobs[index] = result;
      renderJobs();
      if (["complete", "failed"].includes(result.status) || detached) break;
      await new Promise(resolve => setTimeout(resolve, 2000));
    } while (true);
    if (result.status === "failed") message(result.error || "The task stopped. Use Retry to resume.");
    else if (result.status === "complete") {
      message(result.download_url
        ? "Backup ready. Use Download backup below."
        : "Task completed.");
    } else message("The task is continuing on the VPS. Return here to check progress.");
  } catch (error) {
    message(error.message);
  } finally {
    monitoring = false;
    await refresh().catch(error => message(error.message));
  }
}

async function start(body) {
  try {
    message("Adding task to the VPS…");
    const job = await api("jobs", body);
    await refresh();
    if (!monitoring) await monitorJob(job.id);
    else message("Task added to the VPS queue.");
  } catch (error) {
    message(error.message);
  }
}

byId("loginForm").onsubmit = async event => {
  event.preventDefault();
  byId("unlock").disabled = true;
  try {
    await api("unlock", { pin: byId("pin").value });
    byId("pin").value = "";
    message("");
    await refresh();
  } catch (error) {
    message(error.message);
  } finally {
    byId("unlock").disabled = false;
  }
};

byId("keyForm").onsubmit = async event => {
  event.preventDefault();
  try {
    await api("key", { key: byId("apiKey").value.trim() });
    byId("apiKey").value = "";
    await refresh();
    message("API key saved. The VPS worker will use it for the next task.");
  } catch (error) {
    message(error.message);
  }
};

byId("stickersForm").onsubmit = event => {
  event.preventDefault();
  start({
    command: "generate-stickers",
    theme: byId("theme").value,
    count: Number(byId("count").value)
  });
};

byId("bookForm").onsubmit = event => {
  event.preventDefault();
  start({ command: "generate-book", topic: byId("topic").value });
};

document.querySelectorAll("[data-command]").forEach(button => {
  button.onclick = () => start({ command: button.dataset.command });
});

byId("lock").onclick = async () => {
  try {
    await api("lock", {});
    await refresh();
    message("Parent Admin is locked.");
  } catch (error) {
    message(error.message);
  }
};

refresh().catch(error => message(error.message));
