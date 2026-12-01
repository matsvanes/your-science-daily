async function init() {
  const tab = (await browser.tabs.query({ active: true, currentWindow: true }))[0];
  const titleEl = document.getElementById("page-title");
  const urlEl = document.getElementById("page-url");
  const saveButton = document.getElementById("save");
  const statusEl = document.getElementById("status");
  const dashboardUrlInput = document.getElementById("dashboard-url");
  const dashboardPasswordInput = document.getElementById("dashboard-password");
  const urgencyEl = document.getElementById("urgency");
  const noteEl = document.getElementById("note");
  const fulltextSection = document.getElementById("fulltext-section");
  const fulltextMessage = document.getElementById("fulltext-message");
  const captureButton = document.getElementById("capture-fulltext");

  if (tab) {
    titleEl.textContent = tab.title || "Untitled tab";
    urlEl.textContent = tab.url || "";
  }

  const stored = await browser.storage.local.get(["dashboardUrl", "dashboardPassword", "defaultUrgency"]);
  if (stored.dashboardUrl) {
    dashboardUrlInput.value = stored.dashboardUrl;
  }
  if (stored.dashboardPassword) {
    dashboardPasswordInput.value = stored.dashboardPassword;
  }
  if (stored.defaultUrgency) {
    urgencyEl.value = stored.defaultUrgency;
  }

  dashboardUrlInput.addEventListener("change", async () => {
    await browser.storage.local.set({ dashboardUrl: dashboardUrlInput.value.trim() });
  });

  dashboardPasswordInput.addEventListener("change", async () => {
    await browser.storage.local.set({ dashboardPassword: dashboardPasswordInput.value });
  });

  urgencyEl.addEventListener("change", async () => {
    await browser.storage.local.set({ defaultUrgency: urgencyEl.value });
  });

  saveButton.addEventListener("click", async () => {
    if (!tab?.url) {
      setStatus("No active tab URL found.", true);
      return;
    }

    saveButton.disabled = true;
    setStatus("Saving…");
    try {
      const response = await browser.runtime.sendMessage({
        type: "neuronews:add-paper",
        dashboardUrl: dashboardUrlInput.value.trim() || "http://127.0.0.1:8765",
        dashboardPassword: dashboardPasswordInput.value,
        title: tab.title || tab.url,
        url: tab.url,
        urgency: urgencyEl.value,
        note: noteEl.value.trim(),
        source: "firefox-extension",
      });
      if (!response?.ok) {
        throw new Error(response?.error || "Could not save to Your Science Daily");
      }
      noteEl.value = "";
      setStatus("Saved to the Your Science Daily reading list.");
    } catch (error) {
      setStatus(error.message, true);
    } finally {
      saveButton.disabled = false;
    }
  });

  captureButton.addEventListener("click", async () => {
    if (!tab?.url) {
      setStatus("No active tab URL found.", true);
      return;
    }
    captureButton.disabled = true;
    setStatus("Capturing full text from this page…");
    try {
      const response = await browser.runtime.sendMessage({
        type: "neuronews:capture-full-text",
        dashboardUrl: dashboardUrlInput.value.trim() || "http://127.0.0.1:8765",
        dashboardPassword: dashboardPasswordInput.value,
        url: tab.url,
        tabId: tab.id,
      });
      if (!response?.ok) {
        throw new Error(response?.error || "Could not capture full text");
      }
      setStatus(`Full text captured for "${response.title}".`);
      fulltextSection.hidden = true;
    } catch (error) {
      setStatus(error.message, true);
    } finally {
      captureButton.disabled = false;
    }
  });

  // Check whether this tab matches something already staged in the reading
  // list that's still missing full text - only then show the capture
  // section, since it only makes sense once a paper is already pending.
  if (tab?.url) {
    try {
      const pending = await browser.runtime.sendMessage({
        type: "neuronews:check-pending",
        dashboardUrl: dashboardUrlInput.value.trim() || "http://127.0.0.1:8765",
        dashboardPassword: dashboardPasswordInput.value,
        url: tab.url,
      });
      if (pending?.ok && pending.match && !pending.has_full_text) {
        fulltextMessage.textContent = `"${pending.title}" is in your reading list (${pending.urgency.replace("_", " ")}) without full text yet. If you're logged in and viewing the full article now, capture it below.`;
        fulltextSection.hidden = false;
      }
    } catch (error) {
      // Best-effort only - never block the normal save flow on this check.
    }
  }
}

function setStatus(message, isError = false) {
  const statusEl = document.getElementById("status");
  statusEl.textContent = message;
  statusEl.style.color = isError ? "#b91c1c" : "";
}

init().catch((error) => {
  document.getElementById("status").textContent = error.message;
});
