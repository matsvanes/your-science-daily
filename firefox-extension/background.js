browser.runtime.onMessage.addListener((message) => {
  if (message?.type === "neuronews:add-paper") {
    return handleAddPaper(message);
  }
  if (message?.type === "neuronews:check-pending") {
    return handleCheckPending(message);
  }
  if (message?.type === "neuronews:capture-full-text") {
    return handleCaptureFullText(message);
  }
  return Promise.resolve({ ok: false, error: "Unknown message type" });
});

// Matches the dashboard's default NEURONEWS_DASHBOARD_USERNAME - only the
// password actually needs to be set for anything to be protected, so that's
// the only thing exposed in the popup.
const DASHBOARD_USERNAME = "neuronews";

function authHeaders(message) {
  if (!message.dashboardPassword) {
    return {};
  }
  return { Authorization: `Basic ${btoa(`${DASHBOARD_USERNAME}:${message.dashboardPassword}`)}` };
}

function handleAddPaper(message) {
  const dashboardUrl = message.dashboardUrl || "http://127.0.0.1:8765";
  const formData = new URLSearchParams();
  formData.set("title", message.title || "");
  formData.set("url", message.url || "");
  formData.set("urgency", message.urgency || "this_week");
  formData.set("note", message.note || "");
  formData.set("source", message.source || "firefox-extension");
  if (message.paperIdentifier) {
    formData.set("paper_identifier", message.paperIdentifier);
  }
  if (message.paperTitle) {
    formData.set("paper_title", message.paperTitle);
  }

  return fetch(`${dashboardUrl.replace(/\/$/, "")}/curation/add`, {
    method: "POST",
    redirect: "manual",
    headers: {
      "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
      ...authHeaders(message)
    },
    body: formData.toString()
  })
    .then(async (response) => {
      // The dashboard always redirects back to "/" after a successful save.
      // With redirect: "manual", that comes back as an opaque redirect
      // (type "opaqueredirect", status 0) rather than something fetch()
      // can follow cross-origin cleanly — that's expected here, not a failure.
      if (response.type === "opaqueredirect" || response.ok) {
        return { ok: true };
      }
      if (response.status === 401) {
        throw new Error("Dashboard rejected the password (401). Check the Dashboard password field.");
      }
      const text = await response.text();
      throw new Error(text || `Request failed with status ${response.status}`);
    })
    .catch((error) => ({ ok: false, error: error.message }));
}

function handleCheckPending(message) {
  const dashboardUrl = message.dashboardUrl || "http://127.0.0.1:8765";
  const url = new URL(`${dashboardUrl.replace(/\/$/, "")}/api/pending-lookup`);
  url.searchParams.set("url", message.url || "");

  return fetch(url.toString(), { headers: { ...authHeaders(message) } })
    .then((response) => {
      if (!response.ok) {
        throw new Error(`Lookup failed with status ${response.status}`);
      }
      return response.json();
    })
    .then((data) => ({ ok: true, ...data }))
    .catch((error) => ({ ok: false, error: error.message }));
}

async function handleCaptureFullText(message) {
  const dashboardUrl = message.dashboardUrl || "http://127.0.0.1:8765";
  try {
    // Runs in the live, currently-active tab's own DOM - this is the whole
    // point: it can see whatever your authenticated SSO session renders,
    // which a server-side fetch from the dashboard never could. activeTab
    // grants this only because you just invoked the extension on this tab.
    const results = await browser.tabs.executeScript(message.tabId, {
      file: "content-extract.js"
    });
    const fullText = (results && results[0]) || "";
    if (!fullText || fullText.length < 200) {
      return { ok: false, error: "Couldn't find enough article text on this page. Make sure you're on the full article (not an abstract-only page) and logged in." };
    }

    const formData = new URLSearchParams();
    formData.set("url", message.url || "");
    formData.set("full_text", fullText);

    const response = await fetch(`${dashboardUrl.replace(/\/$/, "")}/curation/capture-full-text`, {
      method: "POST",
      headers: {
        "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8",
        ...authHeaders(message)
      },
      body: formData.toString()
    });
    if (response.status === 401) {
      return { ok: false, error: "Dashboard rejected the password (401). Check the Dashboard password field." };
    }
    const data = await response.json();
    return data;
  } catch (error) {
    return { ok: false, error: error.message };
  }
}
