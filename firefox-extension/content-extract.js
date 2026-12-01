// Injected on demand (via activeTab, only when you invoke the extension) to
// grab the rendered page's main article text - including anything only
// visible because you're logged in via SSO/institutional access, since this
// runs in the live page's own DOM, not a server-side fetch. Returns the
// extracted text as this script's completion value.
(function () {
  var MAX_CHARS = 100000;
  var CANDIDATE_SELECTORS = [
    "article",
    "main",
    "[role='main']",
    ".article-body",
    ".fulltext-view",
    "#content",
  ];

  function textLength(el) {
    return (el && el.innerText ? el.innerText : "").length;
  }

  function pickSource() {
    var best = null;
    var bestLen = 0;
    for (var i = 0; i < CANDIDATE_SELECTORS.length; i++) {
      var elements = document.querySelectorAll(CANDIDATE_SELECTORS[i]);
      for (var j = 0; j < elements.length; j++) {
        var len = textLength(elements[j]);
        if (len > bestLen) {
          best = elements[j];
          bestLen = len;
        }
      }
    }
    return best || document.body;
  }

  var source = pickSource();
  var text = (source && source.innerText ? source.innerText : "")
    .replace(/\s+/g, " ")
    .trim();
  return text.slice(0, MAX_CHARS);
})();
