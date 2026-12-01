// Your Science Daily "Add to reading list" bookmarklet - readable source.
//
// Copy this file to add-paper-bookmarklet.js (gitignored - never commit your
// real values), fill in your two values below, then generate the minified
// javascript: URI with: node mobile/build-bookmarklet.js
//
// Unlike capture-bookmarklet.js (which only enriches a paper that's already
// staged), this one adds the current page as a brand new reading-list item
// (default urgency: general) - and, since it's already grabbing the live
// page's DOM, opportunistically captures full text in the same tap if
// there's enough visible text to be worth it (e.g. you're logged in via SSO
// on a paywalled page). If the paper's already in the pool, this just
// enriches it in place rather than creating a duplicate (same merge logic
// the dashboard's own quick-add uses).

(function () {
  // Fill in these two values before building.
  var DASHBOARD_URL = "https://YOUR-SERVICE.onrender.com";
  var PASSWORD = "YOUR_DASHBOARD_PASSWORD";

  var CANDIDATE_SELECTORS = [
    "article",
    "main",
    "[role='main']",
    ".article-body",
    ".fulltext-view",
    "#content",
  ];
  var MAX_CHARS = 100000;
  var MIN_FULL_TEXT_CHARS = 200;

  function pickSource() {
    var best = null;
    var bestLen = 0;
    for (var i = 0; i < CANDIDATE_SELECTORS.length; i++) {
      var elements = document.querySelectorAll(CANDIDATE_SELECTORS[i]);
      for (var j = 0; j < elements.length; j++) {
        var len = (elements[j].innerText || "").length;
        if (len > bestLen) {
          best = elements[j];
          bestLen = len;
        }
      }
    }
    return best || document.body;
  }

  // pubmed.ncbi.nlm.nih.gov is abstract-only - capturing "full text" from it
  // would just be their abstract + page chrome. Not worth blocking the add
  // over (unlike the dedicated capture bookmarklet), since the server
  // already fetches PubMed's real abstract itself when given a PubMed URL -
  // just skip wasting full_text on it here.
  var isPubMedAbstractPage = /(^|\.)pubmed\.ncbi\.nlm\.nih\.gov$/.test(location.hostname);
  var text = (pickSource().innerText || "").replace(/\s+/g, " ").trim().slice(0, MAX_CHARS);
  var fullText = !isPubMedAbstractPage && text.length >= MIN_FULL_TEXT_CHARS ? text : "";

  var endpoint = DASHBOARD_URL.replace(/\/$/, "") + "/curation/add?auth=" + encodeURIComponent(PASSWORD);
  var params = new URLSearchParams();
  params.set("title", document.title || location.href);
  params.set("url", location.href);
  params.set("urgency", "general");
  params.set("source", "mobile-bookmarklet");
  params.set("full_text", fullText);

  fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8" },
    body: params.toString(),
  })
    .then(function (response) {
      // The `?auth=` in the endpoint URL makes the server respond with
      // plain JSON here instead of the redirect its HTML form/extension
      // callers get - simpler and easier to reason about across origins
      // than a "manual redirect" success signal.
      if (!response.ok) {
        throw new Error("HTTP " + response.status);
      }
      return response.json();
    })
    .then(function (data) {
      if (data.ok) {
        alert(fullText ? "Your Science Daily: added to the general pool, with full text captured." : "Your Science Daily: added to the general pool (no full text captured - too little visible text on this page).");
      } else {
        alert("Your Science Daily: " + (data.error || "add failed"));
      }
    })
    .catch(function (error) {
      alert("Your Science Daily: request failed - " + error.message);
    });
})();
